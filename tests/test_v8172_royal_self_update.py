"""v8.17.2 — «التحديث الذي يثبت دائماً» tests — the owner's decree:

the hosting console showed a:updlatest running 5-6 minutes, the royal valve
killing the route mid-install, and the RESTART code dying with it — so the bot
kept «inspecting» the new release forever without ever installing/restarting.

The royal contract now: every update route (updlatest / updvergo / updrollbackgo)
answers INSTANTLY and hands the whole install+restart to a DETACHED job no valve
can kill — the restart ALWAYS runs on success, and every outcome (updated /
no_update / honest failure) reaches the owner's chat. Plus console-visible
UPDATE STAGE lines so the hosting console shows exactly where the installer is.
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for
from fysb import config, db
from fysb.handlers import admin_system, dispatcher
import updater

ADMIN = config.ADMIN_ID or 9001


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    with db.conn() as c:
        c.execute("DELETE FROM audit")
    yield
    with db.conn() as c:
        c.execute("DELETE FROM audit")


def _updated(local="8.17.0", remote="v8.17.1"):
    return {"status": "updated", "local": local, "remote": remote, "files": 214,
            "direction": "upgrade", "rollback_backup": "snap.zip",
            "notice": {"sent": 22, "failed": 3}}


async def _scenario(data: str, install_result=None, install_exc=None,
                    rollback_result=None):
    """Fire the route AND drain its detached update job on the SAME loop —
    the exact production shape (spawn → await)."""
    q = MockQuery(data, ADMIN)
    ctx = MockContext(bot=MockBot())
    upd = type("Update", (), {})()
    upd.callback_query = q
    upd.effective_user = q.from_user
    tasks = []
    real_spawn = admin_system._spawn_update_job

    def capturing(bot, uid, action, install_coro, success_fn, note,
                  success_status="updated"):
        t = real_spawn(bot, uid, action, install_coro, success_fn, note, success_status)
        tasks.append(t)
        return t

    patches = [patch.object(admin_system, "_spawn_update_job", capturing)]
    if install_result is not None or install_exc is not None:
        async def fake_install(bot, target_tag="", force=False):
            if install_exc is not None:
                raise install_exc
            return install_result
        patches.append(patch("fysb.services.update_notices.install", fake_install))
    if rollback_result is not None:
        patches.append(patch.object(updater, "rollback_update",
                                    lambda: dict(rollback_result)))
    calls = []
    patches.append(patch.object(updater, "restart", lambda: calls.append("restart")))
    for pm in patches:
        pm.start()
    try:
        await dispatcher.buttons(upd, ctx)
        for t in tasks:
            await t
    finally:
        for pm in patches:
            pm.stop()
    return q, ctx, calls


def test_updlatest_instant_ack_then_restart_always():
    q, ctx, calls = asyncio.run(_scenario("a:updlatest", install_result=_updated()))
    # 1) the PRESS answered instantly with the royal waiting page (never blocked)
    assert "التحديث الملكي قيد التنفيذ" in page_for(q, ctx)
    assert "بدون أي تدخل" in page_for(q, ctx)
    # 2) the detached job delivered the success message to the owner chat
    sent = [str(m.get("text", "")) for m in ctx.bot.sent
            if str(m.get("chat_id")) == str(ADMIN)]
    assert any("تم تثبيت v8.17.1 بنجاح" in t and "وصل إلى 22 وجهة" in t for t in sent)
    # 3) THE RESTART ALWAYS RAN — the v8.17.0-era bug is dead
    assert calls == ["restart"]
    with db.conn() as c:
        rows = c.execute("SELECT action FROM audit WHERE action LIKE 'self_update%'") \
            .fetchall()
    actions = {r["action"] for r in rows}
    assert "self_update:restart_requested" in actions


def test_updlatest_failure_is_honest_and_never_restarts():
    q, ctx, calls = asyncio.run(_scenario(
        "a:updlatest", install_exc=RuntimeError("github unreachable")))
    assert page_for(q, ctx)
    sent = [str(m.get("text", "")) for m in ctx.bot.sent
            if str(m.get("chat_id")) == str(ADMIN)]
    assert any("تعذّر التحديث" in t and "github unreachable" in t for t in sent)
    assert calls == []                                # no restart on failure — honest


def test_updlatest_no_update_reports_without_restart():
    _q, ctx, calls = asyncio.run(_scenario(
        "a:updlatest",
        install_result={"status": "no_update", "local": "8.17.1"}))
    sent = [str(m.get("text", "")) for m in ctx.bot.sent
            if str(m.get("chat_id")) == str(ADMIN)]
    assert any("أنت على أحدث إصدار بالفعل (v8.17.1)" in t for t in sent)
    assert calls == []


def test_updvergo_restart_contract():
    _q, ctx, calls = asyncio.run(_scenario(
        "a:updvergo:v8.17.1", install_result=_updated(remote="v8.17.1")))
    sent = [str(m.get("text", "")) for m in ctx.bot.sent
            if str(m.get("chat_id")) == str(ADMIN)]
    assert any("تم تثبيت v8.17.1 بنجاح" in t for t in sent)
    assert calls == ["restart"]


def test_updrollbackgo_restart_contract():
    _q, ctx, calls = asyncio.run(_scenario(
        "a:updrollbackgo",
        rollback_result={"status": "rolled_back", "restored_version": "8.17.0",
                         "files": 9}))
    sent = [str(m.get("text", "")) for m in ctx.bot.sent
            if str(m.get("chat_id")) == str(ADMIN)]
    assert any("تم التراجع إلى v8.17.0 بنجاح" in t for t in sent)
    assert calls == ["restart"]


def test_post_install_failure_is_honest_when_delivery_breaks():
    """Even if the success MESSAGE fails to send, the restart still runs —
    delivery is best-effort, the install commit is NOT."""
    calls = []
    with patch.object(admin_system, "_spawn_update_job"), \
         patch("fysb.services.update_notices.install", return_value=None):
        pass  # replaced below by a direct job run
    async def run():
        class BoomBot(MockBot):
            async def send_message(self, chat_id, text, **kw):
                raise RuntimeError("telegram down")
        bot = BoomBot()
        with patch.object(updater, "restart", lambda: calls.append("restart")):
            await admin_system._update_job(
                bot, ADMIN, "latest", _updated_coro(),
                lambda res: "ok", "تعذّر التحديث")
    async def _updated_coro():
        return _updated()
    asyncio.run(run())
    assert calls == ["restart"]                       # restart survives broken delivery


def test_restart_lives_only_in_the_valve_immune_job():
    """STATIC: updater.restart() must exist ONLY inside the detached job — never
    inside any cancellable button route."""
    src = open("fysb/handlers/admin_system.py", encoding="utf-8").read()
    for fn in ("admin_update_latest", "admin_update_ver_go", "admin_update_rollback_go"):
        start = src.index(f"async def {fn}")
        end = src.find("\nasync def ", start + 10)
        body = src[start:end if end != -1 else len(src)]
        assert "updater.restart()" not in body, fn
    job_start = src.index("async def _update_job")
    job_end = src.find("\nasync def ", job_start + 10)
    assert "updater.restart()" in src[job_start:job_end if job_end != -1 else len(src)]


def test_console_stage_lines_exist_in_the_installer():
    """The hosting console must show WHERE the installer is, always."""
    src = open("updater.py", encoding="utf-8").read()
    for marker in ('_stage(f"download started:',
                   '_stage(f"download complete:',
                   '_stage("sha256 verification started")',
                   '_stage("sha256 verified OK")',
                   '_stage("rollback snapshot started")',
                   '_stage("rollback snapshot done")',
                   '_stage(f"extract complete:',
                   '_stage(f"install OK:',
                   '_stage("restart requested (os.execve)")'):
        assert marker in src, marker
