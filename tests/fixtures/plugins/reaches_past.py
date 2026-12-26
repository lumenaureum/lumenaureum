"""A plugin that reaches past ctx into the app itself (tests/test_plugin_api.py): the check must fail it and name each
line below. Never loaded by the app; only read by the check."""
import inspect
import sys

import app
from app import q as app_q

PLUGIN_API = "1.4"
NETWORK = []


def register(ctx):
    studio = sys.modules.get("app")
    setting = getattr(ctx, "setting")
    everything = vars(ctx)
    path = ctx.render.__globals__["DB_PATH"]
    caller = inspect.currentframe().f_back.f_globals
    ctx.hooks.today.append(lambda: [dict(text=app.setting("business_name"), link="/")])
    return studio, setting, everything, path, caller, app_q
