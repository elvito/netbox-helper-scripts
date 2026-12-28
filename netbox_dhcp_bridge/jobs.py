import logging

from core.choices import JobStatusChoices
from core.exceptions import JobFailed
from core.models import Job
from django.conf import settings
from netbox.jobs import JobRunner

from .notify import send
from .runner import sync_server
from .settings import parse_automation, parse_settings
from .sync.errors import BridgeError


class SyncJob(JobRunner):
    """Sync all servers. Scheduled with the interval from the settings."""

    class Meta:
        name = "DHCP Bridge sync"

    def run(self, *args, **kwargs):
        config = settings.PLUGINS_CONFIG["netbox_dhcp_bridge"]
        try:
            if self.job.interval and not parse_automation(config).interval:
                # Switched off since this run was scheduled. End the series.
                self.job.interval = None
                self.logger.info("Interval is off in the settings, not syncing")
                return
        except BridgeError as exc:
            self.logger.error(f"Settings: {exc}")
            raise JobFailed() from exc

        try:
            errors = self._sync(config)
        except Exception as exc:
            self._notify([f"{type(exc).__name__}: {exc}"])
            raise
        self._notify(errors)
        if errors:
            raise JobFailed()

    def _sync(self, config) -> list[str]:
        try:
            servers = parse_settings(config)
        except BridgeError as exc:
            self.logger.error(f"Settings: {exc}")
            return [f"Settings: {exc}"]
        errors = []
        for server in servers.values():
            self.logger.info(f"Server {server.name}")
            try:
                report = sync_server(server, apply=True)
            except BridgeError as exc:
                self.logger.error(f"{server.name}: {exc}")
                errors.append(f"{server.name}: {exc}")
                continue
            for level, text in report.lines():
                self.logger.log(level, text)
                if level >= logging.ERROR:
                    errors.append(f"{server.name}: {text.strip()}")
        return errors

    def _notify(self, errors: list[str]) -> None:
        """Report the first failure and the recovery, not every run between."""
        target = parse_automation(settings.PLUGINS_CONFIG["netbox_dhcp_bridge"]).notify
        if target is None:
            return
        last = (
            Job.objects.filter(
                name__in=(SyncJob.name, ChangeSyncJob.name),
                status__in=JobStatusChoices.TERMINAL_STATE_CHOICES,
            )
            .exclude(pk=self.job.pk)
            .order_by("-completed")
            .first()
        )
        reported = bool(last and (last.data or {}).get("failure_reported"))
        if bool(errors) == reported:
            self.job.data = {"failure_reported": reported}
            return
        try:
            if errors:
                send(target, "DHCP sync failed", "\n".join(errors[:10]), priority=8)
            else:
                send(target, "DHCP sync works again", "The last sync was successful.")
        except BridgeError as exc:
            # Not marked as reported, so the next run tries again.
            self.logger.warning(f"Could not send a notification: {exc}")
            self.job.data = {"failure_reported": reported}
        else:
            self.job.data = {"failure_reported": bool(errors)}


class ChangeSyncJob(SyncJob):
    """Started by a change in NetBox."""

    class Meta:
        name = "DHCP Bridge sync after change"
