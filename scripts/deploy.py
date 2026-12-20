"""Build and deploy the stack with secrets taken from .env.

    python scripts/deploy.py

An alternative to `sam deploy --guided`: secrets are passed as parameter
overrides straight from .env, so they are never written to samconfig.toml.
"""

import os
import subprocess
import sys

import _env

STACK = "planabot"
REGION = "eu-central-1"

_env.require("BOT_TOKEN", "WEBHOOK_SECRET", "OWNER_CHAT_ID")


def run(cmd):
    # shell=True is needed on Windows to find sam.cmd; arguments contain no user input.
    result = subprocess.run(cmd, cwd=_env.ROOT, shell=(os.name == "nt"))
    if result.returncode:
        sys.exit(result.returncode)


def main():
    # SAM_BUILD_DIR: build outside the repo, e.g. when a deep Windows path hits the
    # 260-character limit inside tzdata ("[WinError 206] The filename ... is too long").
    build_dir = os.environ.get("SAM_BUILD_DIR")
    if build_dir:
        run(["sam", "build", "--build-dir", build_dir])
        template = ["--template-file", os.path.join(build_dir, "template.yaml")]
    else:
        run(["sam", "build"])
        template = []
    overrides = [
        f"BotToken={os.environ['BOT_TOKEN']}",
        f"WebhookSecret={os.environ['WEBHOOK_SECRET']}",
        f"OwnerChatId={os.environ['OWNER_CHAT_ID']}",
    ]
    # Optional parameters: sam rejects "Name=" with an empty value, so empty ones
    # are left out and the template default applies (Gemini off, no habit, vocab only).
    optional = {
        "Modules": "MODULES",
        "PlannerVocabHabit": "PLANNER_VOCAB_HABIT",
        "GeminiApiKey": "GEMINI_API_KEY",
        "GeminiModel": "GEMINI_MODEL",
    }
    overrides += [f"{param}={os.environ[env]}" for param, env in optional.items() if os.environ.get(env)]
    run([
        "sam", "deploy", *template,
        "--stack-name", STACK,
        "--region", REGION,
        "--resolve-s3",
        "--capabilities", "CAPABILITY_IAM",
        "--no-confirm-changeset",
        "--no-fail-on-empty-changeset",
        "--parameter-overrides", *overrides,
    ])


if __name__ == "__main__":
    main()
