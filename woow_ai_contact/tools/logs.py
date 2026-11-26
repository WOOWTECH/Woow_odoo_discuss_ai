# -*- coding: utf-8 -*-
"""Server log lines for unexpected failures (no Odoo imports)."""

import logging
import traceback


def log_unexpected(logger, message, args, error, level=logging.ERROR):
    """Log an unexpected failure with its type and where it happened, never its
    text (contract v1 "Secrets"): an exception's text may carry a key, a
    header, an upstream answer, a signed URL or the values of an SQL row. The
    frames show the code lines, not the values. Every handler of this module
    that logs an exception goes through here (tests/test_logs.py checks the
    sources).

    Args:
        logger (logging.Logger): the module's logger
        message (str): %-style message, completed with `args`
        args (tuple): the message's arguments
        error (BaseException): the exception being handled
        level (int): logging level (ERROR by default)
    """
    frames = ''.join(traceback.format_tb(error.__traceback__)).rstrip()
    logger.log(level, message + ' (%s)\n%s', *args, type(error).__name__, frames)
