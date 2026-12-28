from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from core.choices import JobStatusChoices
from core.exceptions import JobFailed
from core.models import Job
from dcim.models import MACAddress
from django.core.management import CommandError, call_command
from django.db.models.signals import post_delete, post_save, pre_delete
from django.test import TestCase, override_settings
from django.utils import timezone
from ipam.models import IPAddress, Prefix
from netbox_dhcp.models import DHCPServer, HostReservation, SharedNetwork, Subnet

from netbox_dhcp_bridge import automation, jobs
from netbox_dhcp_bridge.settings import parse_settings
from netbox_dhcp_bridge.source import load_reservations
from netbox_dhcp_bridge.sync.adapters.memory import MemoryAdapter
from netbox_dhcp_bridge.sync.errors import BridgeError
from netbox_dhcp_bridge.sync.reservation import Reservation


def config(dry_run=False, name="dhcp1", **extra):
    server = {"type": "memory", "scopes": {"192.0.2.0/24": "lan"}, "dry_run": dry_run}
    return {"netbox_dhcp_bridge": {"servers": {name: server}, **extra}}


def res(ip, name="", managed=True):
    return Reservation(f"192.0.2.{ip}", f"02:00:00:00:00:{ip:02x}", name, managed)


class Base(TestCase):
    def setUp(self):
        self.server = DHCPServer.objects.create(name="dhcp1")
        self.subnet = self.make_subnet("lan", "192.0.2.0/24", 1)
        self.adapter = MemoryAdapter()
        patcher = patch(
            "netbox_dhcp_bridge.runner.create_adapter", return_value=self.adapter
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_subnet(self, name, prefix, subnet_id):
        return Subnet.objects.create(
            name=name,
            subnet_id=subnet_id,
            dhcp_server=self.server,
            prefix=Prefix.objects.create(prefix=prefix),
        )

    def reserve(self, ip, **kwargs):
        values = {
            "name": f"host{ip}",
            "hostname": f"host{ip}",
            "subnet": self.subnet,
            "ipv4_address": IPAddress.objects.create(address=f"192.0.2.{ip}/24"),
            "hw_address": MACAddress.objects.create(
                mac_address=f"02:00:00:00:00:{ip:02x}"
            ),
        }
        return HostReservation.objects.create(**{**values, **kwargs})


class SyncTest(Base):
    def sync(self, *args, settings=None):
        out = StringIO()
        with override_settings(PLUGINS_CONFIG=settings or config()):
            call_command("dhcp_bridge_sync", *args, stdout=out, stderr=out)
        return out.getvalue()

    def load(self):
        return load_reservations(
            parse_settings(config()["netbox_dhcp_bridge"])["dhcp1"]
        )

    def test_dry_run_unless_both_switches_are_set(self):
        self.reserve(1)
        self.assertIn("create 192.0.2.1", self.sync())
        with self.assertRaises(CommandError):
            self.sync("--apply", settings=config(dry_run=True))
        self.assertEqual(self.adapter.list("lan"), [])
        self.sync("--apply")
        self.assertEqual(self.adapter.list("lan"), [res(1, "host1")])

    def test_adopt(self):
        self.reserve(1)
        self.adapter.scopes["lan"] = [res(1, "host1", False), res(9, "x", False)]
        self.assertIn("1 adoptable", self.sync("--apply"))
        self.assertFalse(any(r.managed for r in self.adapter.list("lan")))
        self.sync("--apply", "--adopt")
        state = {(r.ip.packed[3], r.managed) for r in self.adapter.list("lan")}
        self.assertEqual(state, {(1, True), (9, False)})

    def test_deleted_mac_or_address_keeps_the_entry(self):
        entries = [self.reserve(1), self.reserve(2), self.reserve(3)]
        self.sync("--apply")
        entries[0].hw_address.delete()
        entries[1].ipv4_address.delete()
        with self.assertRaises(CommandError):
            self.sync("--apply")
        self.assertEqual(len(self.adapter.list("lan")), 3)

    def test_deleted_reservation_is_removed(self):
        self.reserve(1)
        self.reserve(2).delete()
        self.adapter.scopes["lan"] = [res(1, "host1"), res(2, "host2")]
        self.sync("--apply")
        self.assertEqual(self.adapter.list("lan"), [res(1, "host1")])

    def test_limit_for_one_run(self):
        self.reserve(1)
        self.adapter.scopes["lan"] = [res(i, f"host{i}") for i in range(1, 9)]
        with self.assertRaises(CommandError):
            self.sync("--apply")
        self.sync("--apply", "--max-deletes", "7")
        self.assertEqual(self.adapter.list("lan"), [res(1, "host1")])

    def test_reservation_at_server_level_and_other_subnets(self):
        self.reserve(1, subnet=None, dhcp_server=self.server)
        other = self.make_subnet("other", "198.51.100.0/24", 2)
        address = IPAddress.objects.create(address="198.51.100.5/24")
        self.reserve(5, subnet=other, ipv4_address=address)
        source = self.load()
        (scope,) = source.scopes.values()
        self.assertEqual(scope.reservations, [res(1, "host1")])
        self.assertEqual(len(source.problems), 1)

    def test_address_outside_its_subnet_stops_the_scope(self):
        self.reserve(1)
        address = IPAddress.objects.create(address="198.51.100.5/24")
        self.reserve(2, ipv4_address=address)
        with self.assertRaises(CommandError):
            self.sync("--apply")
        self.assertEqual(self.adapter.list("lan"), [])

    def test_unknown_or_inactive_server(self):
        with self.assertRaises(CommandError):
            self.sync(settings=config(name="typo"))
        DHCPServer.objects.update(status="inactive")
        with self.assertRaises(BridgeError):
            self.load()


class JobTest(Base):
    def run_job(self, settings=None, interval=None):
        job = Job(name="test", interval=interval, job_id=uuid4())
        job.save()
        with override_settings(PLUGINS_CONFIG=settings or config()):
            runner = jobs.SyncJob(job)
            try:
                runner.run()
            finally:
                runner.logger.handlers.clear()
        return job

    def test_job_applies_and_respects_dry_run(self):
        self.reserve(1)
        self.run_job(config(dry_run=True))
        self.assertEqual(self.adapter.list("lan"), [])
        self.run_job()
        self.assertEqual(self.adapter.list("lan"), [res(1, "host1")])

    def test_job_never_adopts_and_conflicts_do_not_fail_it(self):
        self.reserve(1)
        self.reserve(2)
        self.adapter.scopes["lan"] = [res(1, "host1", False), res(2, "x", False)]
        self.run_job()
        self.assertFalse(any(r.managed for r in self.adapter.list("lan")))

    def test_job_fails_on_safety_stop(self):
        self.adapter.scopes["lan"] = [res(1, "host1")]
        with self.assertRaises(JobFailed):
            self.run_job()
        self.assertEqual(len(self.adapter.list("lan")), 1)

    def test_series_ends_when_interval_is_switched_off(self):
        self.reserve(1)
        self.assertIsNone(self.run_job(interval=30).interval)
        self.assertEqual(self.adapter.list("lan"), [])
        self.assertEqual(self.run_job(config(interval=30), interval=30).interval, 30)
        self.assertEqual(len(self.adapter.list("lan")), 1)


class NotifyTest(Base):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.broken = False
        patcher = patch("netbox_dhcp_bridge.jobs.send", side_effect=self.fake_send)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_send(self, target, title, message, priority=5):
        if self.broken:
            raise BridgeError("unreachable")
        self.sent.append(title)

    def run_job(self):
        job = Job(name=jobs.SyncJob.name, job_id=uuid4())
        job.save()
        with override_settings(PLUGINS_CONFIG=config(notify={"url": "https://x"})):
            jobs.SyncJob.handle(job)
        return Job.objects.get(pk=job.pk).status

    def test_first_failure_and_recovery_only(self):
        self.adapter.scopes["lan"] = [res(1, "host1")]  # NetBox is empty: stops
        self.assertEqual([self.run_job() for _ in range(3)], ["failed"] * 3)
        self.assertEqual(self.sent, ["DHCP sync failed"])
        self.reserve(1)
        self.assertEqual([self.run_job() for _ in range(2)], ["completed"] * 2)
        self.assertEqual(self.sent, ["DHCP sync failed", "DHCP sync works again"])

    def test_retries_if_the_message_was_not_sent(self):
        self.adapter.scopes["lan"] = [res(1, "host1")]
        self.broken = True
        self.assertEqual(self.run_job(), "failed")
        self.broken = False
        self.run_job()
        self.assertEqual(self.sent, ["DHCP sync failed"])

    def test_unexpected_error_is_reported(self):
        with patch.object(self.adapter, "list", side_effect=ZeroDivisionError("x")):
            self.assertEqual(self.run_job(), "errored")
        self.assertEqual(self.sent, ["DHCP sync failed"])


class ChangeTest(Base):
    def setUp(self):
        super().setUp()
        self.entry = self.reserve(1)
        self.connect(automation.connect_signals)

    def connect(self, connect):
        connect()

        def disconnect():
            for signal in (post_save, post_delete, pre_delete):
                for model in (
                    DHCPServer,
                    SharedNetwork,
                    Subnet,
                    HostReservation,
                    IPAddress,
                    MACAddress,
                ):
                    signal.disconnect(sender=model, dispatch_uid="dhcp_bridge")

        self.addCleanup(disconnect)

    def started(self, action):
        jobs_before = self.waiting().count()
        with self.captureOnCommitCallbacks(execute=True):
            action()
        return self.waiting().count() - jobs_before

    def waiting(self):
        return Job.objects.filter(name=jobs.ChangeSyncJob.name)

    def test_one_job_for_many_changes(self):
        def edit():
            for name in ("a", "b", "c"):
                self.entry.hostname = name
                self.entry.save()

        self.assertEqual(self.started(edit), 1)
        self.assertEqual(self.started(edit), 0)
        self.waiting().update(status=JobStatusChoices.STATUS_RUNNING)
        self.assertEqual(self.started(edit), 1)

    def test_lost_job_does_not_block(self):
        self.assertEqual(self.started(self.entry.save), 1)
        self.waiting().update(scheduled=timezone.now() - timedelta(hours=1))
        self.assertEqual(self.started(self.entry.save), 1)

    def test_only_addresses_in_use_matter(self):
        def create():
            IPAddress.objects.create(address="192.0.2.99/24")
            MACAddress.objects.create(mac_address="02:00:00:00:00:99")

        self.assertEqual(self.started(create), 0)
        self.assertEqual(
            self.started(IPAddress.objects.get(address="192.0.2.99/24").delete), 0
        )
        self.assertEqual(self.started(self.entry.ipv4_address.save), 1)

    def test_deleting_the_mac_starts_a_job(self):
        self.assertEqual(self.started(self.entry.hw_address.delete), 1)

    def test_failure_to_start_does_not_break_the_edit(self):
        with patch.object(jobs.ChangeSyncJob, "enqueue", side_effect=OSError("redis")):
            with self.assertLogs("netbox_dhcp_bridge", "ERROR"):
                self.assertEqual(self.started(self.entry.save), 0)
