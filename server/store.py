"""Where events and readings are kept: Postgres (Tiger Data) when a database
URL is set, otherwise in memory, so the demo runs with nothing configured."""
import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .rules import BOX_EVENTS

SCHEMA = Path(__file__).with_name("schema.sql").read_text()
PATIENCE = 8    # seconds to wait for the database before carrying on from memory


class MemoryStore:
    kind = "memory"
    error = None

    def __init__(self):
        self.grid, self.rows, self.access = {}, [], []

    async def init(self):
        pass

    def add_grid(self, t, source, row):
        self.grid[(t, source)] = dict(row, time=t, source=source)

    def add(self, row):
        """Keep one row from Engine.record()."""
        self.rows.append(row)

    def add_access(self, who, what):
        self.access.append({"time": datetime.now(timezone.utc), "who": who, "what": what})

    async def saved(self):
        pass

    async def since(self, start):
        return [r for r in self.rows if r["time"] >= start]

    async def recent_events(self, rid, limit):
        rows = [r for r in self.rows if r["resident_id"] == rid and r["what"] in BOX_EVENTS]
        return [{"time": r["time"] - timedelta(minutes=r["minutes"] or 0), "kind": r["what"], "simulated": r["simulated"]}
                for r in rows[-limit:][::-1]]

    async def recent_access(self, limit):
        return self.access[-limit:][::-1]

    async def grid_hourly(self, start, end, source):
        rows = [r for (t, s), r in self.grid.items() if s == source and start <= t < end]
        return sorted(rows, key=lambda r: r["time"])


class PgStore:
    kind = "postgres"

    def __init__(self, url):
        self.url, self.conn, self.lock = url, None, asyncio.Lock()
        self.timescale = False
        self.waiting, self.writer, self.error = deque(), None, None

    async def init(self):
        cur = await self._run("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
        self.timescale = await cur.fetchone() is not None
        self.kind = "tiger data (timescaledb)" if self.timescale else "postgres"

    async def _run(self, sql, args=None):
        import psycopg
        async with self.lock:
            if not self.conn or self.conn.closed:
                conn = await psycopg.AsyncConnection.connect(self.url, autocommit=True, connect_timeout=PATIENCE, tcp_user_timeout=10_000,
                                                             keepalives_idle=5, keepalives_interval=2, keepalives_count=3)
                try:
                    await conn.execute(f"SET statement_timeout = '{PATIENCE}s'")     # or a locked table keeps the server from starting
                    await conn.execute(SCHEMA)
                except Exception:
                    await conn.close()
                    raise
                self.conn = conn
            return await self.conn.execute(sql, args)

    async def _rows(self, sql, args):
        cur = await self._run(sql, args)
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in await cur.fetchall()]

    # Writes go through a queue: a call for help goes out whether or not the database answers.
    # shortcut: the queue is in memory; a crash while the database is away loses what's in it.
    def _write(self, sql, args):
        self.waiting.append((sql, args))
        if not self.writer or self.writer.done():
            self.writer = asyncio.create_task(self._empty())

    async def _empty(self):
        import psycopg
        while self.waiting:
            try:
                await self._run(*self.waiting[0])
                self.error = None
            except (psycopg.OperationalError, psycopg.InterfaceError, psycopg.errors.ReadOnlySqlTransaction, OSError) as e:
                self.error = f"{type(e).__name__}: {e}"[:300]      # it's away, so keep the order and try again
                await asyncio.sleep(2)
                continue
            except Exception as e:      # one row it won't take must not hold up the ones behind it
                print(f"[store] dropped a row: {type(e).__name__}: {e}", flush=True)
            self.waiting.popleft()

    async def saved(self):
        """Wait a moment for the last writes, so a crash right after a press doesn't lose it."""
        if self.waiting and not self.error:
            await asyncio.wait({self.writer}, timeout=2)

    async def close(self):
        await self.saved()
        if self.conn:
            await self.conn.close()

    def add_grid(self, t, source, row):
        self._write(
            "INSERT INTO grid_readings (time, source, ail_mw, price, cushion_mw, temp_c, level) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (time, source) DO NOTHING",
            (t, source, row.get("ail_mw"), row.get("price"), row.get("cushion_mw"), row.get("temp_c"), row.get("level")))

    def add(self, r):
        if r["what"] in BOX_EVENTS:
            self._write("INSERT INTO device_events (time, resident_id, kind, simulated, minutes) VALUES (%s, %s, %s, %s, %s)",
                        (r["time"], r["resident_id"], r["what"], r["simulated"], r["minutes"]))
        else:
            self._write("INSERT INTO alert_log (time, alert_id, resident_id, action, detail, minutes) VALUES (%s, %s, %s, %s, %s, %s)",
                        (r["time"], r["alert_id"], r["resident_id"], r["what"], r["who"], r["minutes"]))

    def add_access(self, who, what):
        self._write("INSERT INTO access_log (who, what) VALUES (%s, %s)", (who, what))

    async def since(self, start):
        """The rows add() stored, in order. Of the movements only the newest matters."""
        return await self._rows(
            "SELECT time, resident_id, kind AS what, NULL AS who, minutes, 0 AS alert_id, simulated, seq "
            "FROM device_events WHERE time >= %(start)s AND kind <> 'motion' "
            "UNION ALL (SELECT DISTINCT ON (resident_id) time, resident_id, kind, NULL, 0, 0, false, seq "
            "FROM device_events WHERE time >= %(start)s AND kind = 'motion' ORDER BY resident_id, seq DESC NULLS LAST, time DESC) "
            "UNION ALL SELECT time, resident_id, action, detail, minutes, alert_id, false, seq "
            "FROM alert_log WHERE time >= %(start)s "
            "ORDER BY seq NULLS FIRST, time", {"start": start})

    async def recent_events(self, rid, limit):
        return await self._rows("SELECT time - make_interval(secs => coalesce(minutes, 0) * 60) AS time, kind, simulated "
                                "FROM device_events WHERE resident_id = %s ORDER BY device_events.time DESC LIMIT %s", (rid, limit))

    async def recent_access(self, limit):
        return await self._rows("SELECT time, who, what FROM access_log ORDER BY time DESC LIMIT %s", (limit,))

    async def grid_hourly(self, start, end, source):
        bucket = "time_bucket('1 hour', time)" if self.timescale else "date_trunc('hour', time)"
        return await self._rows(
            f"SELECT {bucket} AS time, avg(ail_mw) AS ail_mw, avg(price) AS price, avg(temp_c) AS temp_c "
            f"FROM grid_readings WHERE source = %s AND time >= %s AND time < %s GROUP BY 1 ORDER BY 1",
            (source, start, end))
