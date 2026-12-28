"""Start syncs by schedule and after changes in NetBox."""

import logging
from datetime import timedelta

from core.choices import JobStatusChoices
from core.models import Job
from dcim.models import MACAddress
from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete
from django.utils import timezone
from ipam.models import IPAddress
from netbox.jobs import system_job
from netbox_dhcp.models import DHCPServer, HostReservation, SharedNetwork, Subnet

from .jobs import ChangeSyncJob, SyncJob
from .settings import parse_automation
from .sync.errors import BridgeError

logger = logging.getLogger("netbox_dhcp_bridge")

# Collects several edits in a row into one sync.
DELAY = timedelta(seconds=10)
# A job that should have run this long ago is lost and must not block new ones.
LOST = timedelta(minutes=10)


def set_up() -> None:
    try:
        automation = parse_automation(settings.PLUGINS_CONFIG["netbox_dhcp_bridge"])
    except BridgeError:
        return  # Reported by the system check.
    if automation.interval:
        system_job(interval=automation.interval)(SyncJob)
    if automation.sync_on_change:
        connect_signals()


def connect_signals() -> None:
    for model in (DHCPServer, SharedNetwork, Subnet, HostReservation):
        post_save.connect(_changed, sender=model, dispatch_uid="dhcp_bridge")
        post_delete.connect(_changed, sender=model, dispatch_uid="dhcp_bridge")
    for model in (IPAddress, MACAddress):
        post_save.connect(_part_changed, sender=model, dispatch_uid="dhcp_bridge")
        # Afterwards the reservation no longer refers to the deleted object.
        pre_delete.connect(_part_changed, sender=model, dispatch_uid="dhcp_bridge")


def _changed(sender, **kwargs) -> None:
    if not kwargs.get("raw"):
        transaction.on_commit(_enqueue)


def _part_changed(sender, instance, **kwargs) -> None:
    """Most addresses belong to no reservation and need no sync."""
    if kwargs.get("created"):
        return
    key = "ipv4_address" if sender is IPAddress else "hw_address"
    if HostReservation.objects.filter(**{key: instance}).exists():
        _changed(sender, **kwargs)


def _enqueue() -> None:
    now = timezone.now()
    try:
        waiting = Job.objects.filter(
            name=ChangeSyncJob.name,
            status__in=(
                JobStatusChoices.STATUS_PENDING,
                JobStatusChoices.STATUS_SCHEDULED,
            ),
            scheduled__gt=now - LOST,
        )
        if not waiting.exists():
            ChangeSyncJob.enqueue(schedule_at=now + DELAY)
    except Exception:
        # The change is saved. The next scheduled sync will pick it up.
        logger.exception("Could not start a sync after a change")
