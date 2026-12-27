"""Connect the unchanged driver_bot module to the existing command client."""
import os
from pathlib import Path
import sqlite3

_number_source=None
_number_guild_id=None

def assigned_number(user_id):
    """Read authoritative persisted allocation, not a nickname or user claim."""
    if _number_source is None or _number_guild_id is None:return None
    try:
        number=_number_source.get_number(_number_guild_id,user_id)
        return number if type(number) is int and 1<=number<=999 and _number_source.get_owner(_number_guild_id,number)==user_id else None
    except sqlite3.Error:return None

async def install(client, guild_id, onboarding_handler=None):
    global _number_source,_number_guild_id
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    if getattr(client, "_driver_numbers_installed", False):
        return
    mount = Path("/driver-number-data")
    if not os.path.ismount(mount):
        raise RuntimeError("Driver number persistent volume is not mounted")
    import driver_bot as source
    commands = source.bot.tree.get_commands()
    for command in commands:
        if client.tree.get_command(command.name):
            raise RuntimeError(f"Driver number command conflict: {command.name}")
    source.db.close()
    source.DB_PATH = str(mount / "drivers.db")
    # Import creates the original schema; initialize the persistent copy using
    # the same schema and migration, without changing the supplied source.
    source.db = sqlite3.connect(source.DB_PATH)
    source.db.execute("""CREATE TABLE IF NOT EXISTS drivers (
        guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        number INTEGER NOT NULL, PRIMARY KEY (guild_id, user_id),
        UNIQUE (guild_id, number))""")
    if "assigned_at" not in [r[1] for r in source.db.execute("PRAGMA table_info(drivers)")]:
        source.db.execute("ALTER TABLE drivers ADD COLUMN assigned_at INTEGER")
    source.db.commit()
    source.bot = client
    _number_source,_number_guild_id=source,guild_id
    async def on_message(message):
        if message.guild and message.guild.id == guild_id:
            if onboarding_handler and await onboarding_handler(message,source):
                return
            await source.on_message(message)
    for command in commands:
        if command.name != "testwelcome":
            client.tree.add_command(command)
    client.add_listener(on_message, "on_message")
    client._driver_numbers_installed = True
    print("DRIVER NUMBER INTEGRATION READY", flush=True)
