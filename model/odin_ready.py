"""Gets an existing database ready for the ODIN news and events page when the server starts.

Without this, a server that pulls the code needs scripts/db_upgrade.py and then
scripts/init_odin_site.py run by hand before the News page shows anything. The step here does
only the two things that page needs, and only when they are missing, so it is safe on every start.
"""
from __init__ import app, db
from model.odin_page import OdinPage, initOdinPages
from model.odin_section import OdinSection, initOdinSections
from model.odin_update import OdinUpdate

PAGE = 'news'


def readyOdinUpdates():
    """Adds the news and events table and the news page when the database has the ODIN pages but
    not these. Returns what it did, as a list of words. A database with no ODIN pages table is
    left alone: scripts/db_init.py builds that one whole. Nothing saved is replaced. A problem is
    logged and the server still starts, so the rest of the site keeps working."""
    done = []
    try:
        tables = db.inspect(db.engine).get_table_names()
        if OdinPage.__tablename__ not in tables or OdinSection.__tablename__ not in tables:
            return done
        if OdinUpdate.__tablename__ not in tables:
            OdinUpdate.__table__.create(db.engine, checkfirst=True)
            done.append('table')
        if OdinPage.named(PAGE) is None:
            initOdinPages()
            done.append('page')
        if not OdinSection.for_page(PAGE):
            initOdinSections()
            done.append('sections')
    except Exception as error:
        # Several server workers start at once, so another one may have added the same thing
        # first. That, or any other problem here, must not stop the server.
        db.session.rollback()
        app.logger.warning("ODIN news and events was not made ready: %s", error.__class__.__name__)
    return done
