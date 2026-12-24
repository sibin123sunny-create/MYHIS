\set ON_ERROR_STOP on
SET log_min_error_statement = panic;
\echo Choose a NEW password for the postgres administrator (nothing shows while you type):
\password postgres
\getenv pw HMS_TEST_PW
SELECT 'CREATE ROLE hms_test_user LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hms_test_user') \gexec
ALTER ROLE hms_test_user LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';
SELECT 'CREATE DATABASE hms_test OWNER hms_test_user ENCODING ''UTF8'' TEMPLATE template0 LOCALE_PROVIDER builtin BUILTIN_LOCALE ''C.UTF-8'' LOCALE ''C''' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'hms_test') \gexec
ALTER SYSTEM SET listen_addresses = 'localhost';
