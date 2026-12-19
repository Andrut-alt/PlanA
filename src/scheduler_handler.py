"""Entry point for EventBridge Scheduler: {"kind": "<module>.<job>"}, e.g. "vocab.reminder".

Old plain kinds ("morning", "evening", "late", "weekly") mean planner jobs.
A job of a module that is switched off (MODULES) is skipped quietly, so the
schedules in template.yaml can stay as they are.
Times are configured in template.yaml (Europe/Kyiv).
"""

import logging
import os

import modules

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def lambda_handler(event, context):
    kind = (event or {}).get("kind") or ""
    chat_id = int(os.environ["OWNER_CHAT_ID"])
    try:
        sent = run(kind, chat_id)
    except Exception:
        # Do not re-raise: an async retry would resend messages that already went out.
        logger.exception("Scheduler run failed: %s", kind)
        return {"ok": False, "kind": kind}
    logger.info("Scheduler %s: sent %d message(s)", kind, sent)
    return {"ok": True, "kind": kind, "sent": sent}


def run(kind, chat_id):
    """Run the job for `kind`. Returns how many messages were sent."""
    module_name, _, job_name = kind.rpartition(".")
    module_name = module_name or "planner"
    if module_name not in modules.AVAILABLE:
        raise ValueError(f"Unknown kind: {kind!r}")

    module = modules.get(module_name)
    if module is None:
        logger.info("Module %s is off, skipping %s", module_name, kind)
        return 0
    job = module.jobs.get(job_name)
    if job is None:
        raise ValueError(f"Unknown kind: {kind!r}")
    return job(chat_id)
