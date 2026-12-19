"""Bot-wide texts (HTML parse mode). Module texts live in <module>/views.py."""

import modules

GREETING = "Привіт! Я PlanA 👋"
ERROR = "Щось пішло не так 😕 Спробуй ще раз."
UNKNOWN = "Не розумію 🤔 /start — список команд."
UNKNOWN_FILE = "Не знаю, що робити з цим файлом 🤔"
COMMON_HELP = "/export — бекап усіх даних"


def help_text():
    sections = [m.help for m in modules.enabled() if m.help]
    return "\n\n".join([GREETING, *sections, COMMON_HELP])
