-- Functions the translated SQL calls (dbapi.to_postgres): dates are text, and the answers are SQLite's. Applied at every upgrade.
-- Rules: IMPLEMENTATION_PLAN.md, phase 57d-2. Reference versions and test cases: tests/sql_report.py.

-- The moment in a stored text ('2026-12-23', '2026-12-23 10:15', …:59), or NULL. 30 February is 2 March, as in SQLite.
CREATE OR REPLACE FUNCTION moment_of(t text) RETURNS timestamp LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
    m text[] := regexp_match(t, '^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[ T]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.[0-9]+)?)?)?$');
BEGIN
    IF m IS NULL OR m[1] = '0000' OR m[2] NOT BETWEEN '01' AND '12' OR m[3] NOT BETWEEN '01' AND '31'
       OR m[4] > '23' OR m[5] > '59' OR m[6] > '59' THEN
        RETURN NULL;
    END IF;
    RETURN make_timestamp(m[1]::int, m[2]::int, 1, coalesce(m[4], '0')::int, coalesce(m[5], '0')::int, coalesce(m[6], '0')::int)
           + make_interval(days => m[3]::int - 1);
END $$;

CREATE OR REPLACE FUNCTION moment_text(t timestamp) RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
BEGIN
    IF t < timestamp '0001-01-01' OR t >= timestamp '10000-01-01' THEN
        RETURN NULL;
    END IF;
    RETURN to_char(t, 'YYYY-MM-DD HH24:MI:SS');
END $$;

CREATE OR REPLACE FUNCTION time_of(t text) RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN moment_text(moment_of(t));

-- A well-formed stored text is its own day: the slow way took 7-10 s for the 200,000 visits of one year (57d-4c). The lists that ask
-- for one day also have an index on it (scripts/make_pg_schema.py, DAYS).
CREATE OR REPLACE FUNCTION day_of(t text) RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN CASE WHEN t ~ '^(?!0000)[0-9]{4}-((0[1-9]|1[0-2])-(0[1-9]|1[0-9]|2[0-8])|(0[13-9]|1[0-2])-(29|30)|(0[13578]|1[02])-31)([ T]([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?)?$'
                THEN substr(t, 1, 10) ELSE substr(moment_text(moment_of(t)), 1, 10) END;

CREATE OR REPLACE FUNCTION julian_day(t text) RETURNS double precision LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN extract(epoch FROM moment_of(t) - timestamp '2000-01-01')::double precision / 86400 + 2451544.5;

-- time_shift('2026-01-31', '+1 month') is 3 March, as in SQLite: the day number is kept and runs over.
CREATE OR REPLACE FUNCTION time_shift(t text, shift text) RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
    at timestamp := moment_of(t);
    m text[] := regexp_match(shift, '^([+-]?[0-9]+(?:\.[0-9]+)?) (second|minute|hour|day|month|year)s?$', 'i');
    months int;
BEGIN
    IF at IS NULL OR m IS NULL THEN
        RETURN NULL;
    END IF;
    IF lower(m[2]) NOT IN ('month', 'year') THEN
        RETURN moment_text(at + m[1]::double precision * ('1 ' || m[2])::interval);
    END IF;
    months := substr(t, 1, 4)::int * 12 + substr(t, 6, 2)::int - 1
              + trunc(m[1]::numeric)::int * CASE lower(m[2]) WHEN 'year' THEN 12 ELSE 1 END;
    IF months NOT BETWEEN 12 AND 119999 THEN
        RETURN NULL;
    END IF;
    RETURN moment_text(make_timestamp(months / 12, months % 12 + 1, 1, 0, 0, 0) + make_interval(days => substr(t, 9, 2)::int - 1)
                       + (at - date_trunc('day', at)));
END $$;

-- The hospital's clock: the application sets hms.time_zone on each connection. Without it these fail, on purpose.
CREATE OR REPLACE FUNCTION now_local() RETURNS text LANGUAGE sql STABLE PARALLEL SAFE
    RETURN to_char(statement_timestamp() AT TIME ZONE current_setting('hms.time_zone'), 'YYYY-MM-DD HH24:MI:SS');

CREATE OR REPLACE FUNCTION today_local() RETURNS text LANGUAGE sql STABLE PARALLEL SAFE
    RETURN substr(now_local(), 1, 10);

-- SQLite's round(): the exact stored number, half away from zero. round(x::numeric, n) would cut x to 15 digits first
-- (3627.225 is stored a little below: 3627.22, not .23). The number is taken apart into mantissa and power of two.
CREATE OR REPLACE FUNCTION round_to(x double precision, n integer) RETURNS double precision
    LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
    bits bigint;
    power int;
    mantissa bigint;
    half numeric;
    units numeric;
BEGIN
    IF n NOT BETWEEN 0 AND 15 THEN
        RAISE EXCEPTION 'round_to: % decimals', n USING ERRCODE = 'invalid_parameter_value';
    END IF;
    IF x IN ('NaN', 'Infinity', '-Infinity') OR abs(x) >= 4503599627370496 THEN  -- no decimals left from 2^52
        RETURN x;
    END IF;
    bits := ('x' || encode(float8send(abs(x)), 'hex'))::bit(64)::bigint;
    power := 1075 - (bits >> 52)::int;                       -- abs(x) = mantissa / 2^power
    IF power > 120 THEN                                      -- below 1e-20
        RETURN 0;
    END IF;
    mantissa := (bits & 4503599627370495) | 4503599627370496;
    half := 1;
    FOR _i IN 1 .. power - 1 LOOP
        half := half * 2;
    END LOOP;
    units := div(mantissa * ('1e' || n)::numeric + half, half * 2);
    RETURN sign(x) * (units::text || 'e-' || n)::double precision;
END $$;

-- E2: the facility new rows belong to, and the facilities whose rows this connection sees. Not set: none.
CREATE OR REPLACE FUNCTION here() RETURNS bigint LANGUAGE sql STABLE PARALLEL SAFE
    RETURN nullif(current_setting('hms.facility', true), '')::bigint;
CREATE OR REPLACE FUNCTION visible_facilities() RETURNS bigint[] LANGUAGE sql STABLE PARALLEL SAFE
    RETURN coalesce(nullif(current_setting('hms.facilities', true), ''), '{}')::bigint[];
-- E2-3: while one patient's record is read across the group (`sites.everywhere`) more facilities can be read, never changed.
CREATE OR REPLACE FUNCTION readable_facilities() RETURNS bigint[] LANGUAGE sql STABLE PARALLEL SAFE
    RETURN coalesce(nullif(current_setting('hms.readable', true), ''), nullif(current_setting('hms.facilities', true), ''), '{}')::bigint[];
