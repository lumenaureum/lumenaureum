"""The same plugin written with ctx alone (tests/test_plugin_api.py): the check passes it."""
PLUGIN_API = "1.4"
NETWORK = []


def register(ctx):
    def today():
        return [dict(text=f"Hello from {ctx.studio()['name'] or 'the studio'}", link="/")]

    @ctx.on_host_check
    def host_line():
        if not ctx.links.ready():
            return None
        return dict(ok=True, text="The web host answers.")

    ctx.hooks.today.append(today)
    if getattr(ctx, "signed_copies", None) is None:
        ctx.app.logger.info("this app keeps no signed copies")
