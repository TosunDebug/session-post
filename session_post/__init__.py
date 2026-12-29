"""Durable local messages between explicitly paired sessions."""

from .mailbox import Mailbox, MailboxError

__all__ = ["Mailbox", "MailboxError"]
