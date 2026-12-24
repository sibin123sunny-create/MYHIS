-- Audit rows and issued e-invoices can't be changed, deleted or emptied (as in security.TRIGGERS and einvoice.TRIGGERS).
-- An integrity error, so that the application sees the same kind of error as on SQLite.
CREATE OR REPLACE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '%', TG_ARGV[0] USING ERRCODE = 'integrity_constraint_violation';
END $$;

CREATE OR REPLACE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION refuse_change('audit_log rows cannot be changed');
CREATE OR REPLACE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION refuse_change('audit_log rows cannot be deleted');
CREATE OR REPLACE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('audit_log rows cannot be deleted');
CREATE OR REPLACE TRIGGER einvoices_no_update BEFORE UPDATE ON einvoices
    FOR EACH ROW EXECUTE FUNCTION refuse_change('issued e-invoices cannot be changed');
CREATE OR REPLACE TRIGGER einvoices_no_delete BEFORE DELETE ON einvoices
    FOR EACH ROW EXECUTE FUNCTION refuse_change('issued e-invoices cannot be deleted');
CREATE OR REPLACE TRIGGER einvoices_no_truncate BEFORE TRUNCATE ON einvoices
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('issued e-invoices cannot be deleted');
