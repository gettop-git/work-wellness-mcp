"""Stable error codes returned to the model in ToolResult.error.code.

Codes never change once published: the model (and tests) may rely on them.
"""

INVALID_INPUT = "invalid_input"
NO_DATA = "no_data"
DB_READ_FAILED = "db_read_failed"
DB_WRITE_FAILED = "db_write_failed"
EMAIL_NOT_CONFIGURED = "email_not_configured"
EMAIL_SEND_FAILED = "email_send_failed"
INTERNAL_ERROR = "internal_error"

HINTS = {
    INVALID_INPUT: "Check the argument ranges in the tool description and call again.",
    NO_DATA: "Start the tracker (python -m tracker) and work for a few minutes, "
    "or run scripts/seed_demo_data.py to create demo data.",
    DB_READ_FAILED: "Make sure DB_PATH in .env is the same for the tracker and the server.",
    DB_WRITE_FAILED: "Check that the data folder is writable and the disk is not full.",
    EMAIL_NOT_CONFIGURED: "Fill SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD and REPORT_TO_EMAIL in .env.",
    EMAIL_SEND_FAILED: "For Gmail use an App Password and port 587. See details for the SMTP error.",
    INTERNAL_ERROR: "Unexpected error. See the server log (stderr) for the traceback.",
}
