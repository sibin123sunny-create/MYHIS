\set ON_ERROR_STOP on
-- Only the empty test database: the tests make their tables themselves and remove them.
DROP DATABASE IF EXISTS hms_test WITH (FORCE);
CREATE DATABASE hms_test OWNER hms_test_user ENCODING 'UTF8' TEMPLATE template0 LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LOCALE 'C';
