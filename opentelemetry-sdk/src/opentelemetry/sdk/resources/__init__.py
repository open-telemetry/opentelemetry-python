# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""
This package implements `OpenTelemetry Resources
<https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/resource/sdk.md#resource-sdk>`_:

    *A Resource is an immutable representation of the entity producing
    telemetry. For example, a process producing telemetry that is running in
    a container on Kubernetes has a Pod name, it is in a namespace and
    possibly is part of a Deployment which also has a name. All three of
    these attributes can be included in the Resource.*

Resource objects are created with `Resource.create`, which accepts attributes
(key-values). Resources should NOT be created via constructor except by `ResourceDetector`
instances which can't use `Resource.create` to avoid infinite loops. Working with
`Resource` objects should only be done via the Resource API methods. Resource
attributes can also be passed at process invocation in the
:envvar:`OTEL_RESOURCE_ATTRIBUTES` environment variable. You should register
your resource with the  `opentelemetry.sdk.trace.TracerProvider` by passing
them into their constructors. The `Resource` passed to a provider is available
to the exporter, which can send on this information as it sees fit.

.. code-block:: python

    trace.set_tracer_provider(
        TracerProvider(
            resource=Resource.create(
                {
                    "service.name": "shoppingcart",
                    "service.instance.id": "instance-12",
                }
            ),
        ),
    )
    print(trace.get_tracer_provider().resource.attributes)

    {
        "telemetry.sdk.language": "python",
        "telemetry.sdk.name": "opentelemetry",
        "telemetry.sdk.version": "0.13.dev0",
        "service.name": "shoppingcart",
        "service.instance.id": "instance-12",
    }

Note that the OpenTelemetry project documents certain `"standard attributes"
<https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/resource/semantic_conventions/README.md>`_
that have prescribed semantic meanings, for example ``service.name`` in the
above example.
"""

# ResourceAttributes is deprecated
# pyright: reportDeprecated=false

import abc
import concurrent.futures
import logging
import os
import platform
import socket
import subprocess
import sys
import threading
import uuid
from collections.abc import Mapping, Sequence
from json import dumps
from types import ModuleType
from urllib import parse

from opentelemetry.attributes import BoundedAttributes
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPERIMENTAL_RESOURCE_DETECTORS,
    OTEL_RESOURCE_ATTRIBUTES,
    OTEL_SERVICE_NAME,
    parse_string_env_var,
)
from opentelemetry.sdk.version import (
    __version__ as _OPENTELEMETRY_SDK_VERSION,
)
from opentelemetry.semconv.resource import ResourceAttributes
from opentelemetry.util.types import AnyValue

psutil: ModuleType | None = None

try:
    import psutil as psutil_module

    psutil = psutil_module
except ImportError:
    pass

# Only available on Windows, where it is used to read the MachineGuid for host.id.
winreg: ModuleType | None = None

try:
    import winreg as winreg_module

    winreg = winreg_module
except ImportError:
    pass

LabelValue = AnyValue
Attributes = Mapping[str, LabelValue]
logger = logging.getLogger(__name__)
CLOUD_PROVIDER = ResourceAttributes.CLOUD_PROVIDER
CLOUD_ACCOUNT_ID = ResourceAttributes.CLOUD_ACCOUNT_ID
CLOUD_REGION = ResourceAttributes.CLOUD_REGION
CLOUD_AVAILABILITY_ZONE = ResourceAttributes.CLOUD_AVAILABILITY_ZONE
CONTAINER_NAME = ResourceAttributes.CONTAINER_NAME
CONTAINER_ID = ResourceAttributes.CONTAINER_ID
CONTAINER_IMAGE_NAME = ResourceAttributes.CONTAINER_IMAGE_NAME
CONTAINER_IMAGE_TAG = ResourceAttributes.CONTAINER_IMAGE_TAG
DEPLOYMENT_ENVIRONMENT = ResourceAttributes.DEPLOYMENT_ENVIRONMENT
FAAS_NAME = ResourceAttributes.FAAS_NAME
FAAS_ID = ResourceAttributes.FAAS_ID
FAAS_VERSION = ResourceAttributes.FAAS_VERSION
FAAS_INSTANCE = ResourceAttributes.FAAS_INSTANCE
HOST_NAME = ResourceAttributes.HOST_NAME
HOST_ARCH = ResourceAttributes.HOST_ARCH
HOST_ID = ResourceAttributes.HOST_ID
HOST_TYPE = ResourceAttributes.HOST_TYPE
HOST_IMAGE_NAME = ResourceAttributes.HOST_IMAGE_NAME
HOST_IMAGE_ID = ResourceAttributes.HOST_IMAGE_ID
HOST_IMAGE_VERSION = ResourceAttributes.HOST_IMAGE_VERSION
KUBERNETES_CLUSTER_NAME = ResourceAttributes.K8S_CLUSTER_NAME
KUBERNETES_NAMESPACE_NAME = ResourceAttributes.K8S_NAMESPACE_NAME
KUBERNETES_POD_UID = ResourceAttributes.K8S_POD_UID
KUBERNETES_POD_NAME = ResourceAttributes.K8S_POD_NAME
KUBERNETES_CONTAINER_NAME = ResourceAttributes.K8S_CONTAINER_NAME
KUBERNETES_REPLICA_SET_UID = ResourceAttributes.K8S_REPLICASET_UID
KUBERNETES_REPLICA_SET_NAME = ResourceAttributes.K8S_REPLICASET_NAME
KUBERNETES_DEPLOYMENT_UID = ResourceAttributes.K8S_DEPLOYMENT_UID
KUBERNETES_DEPLOYMENT_NAME = ResourceAttributes.K8S_DEPLOYMENT_NAME
KUBERNETES_STATEFUL_SET_UID = ResourceAttributes.K8S_STATEFULSET_UID
KUBERNETES_STATEFUL_SET_NAME = ResourceAttributes.K8S_STATEFULSET_NAME
KUBERNETES_DAEMON_SET_UID = ResourceAttributes.K8S_DAEMONSET_UID
KUBERNETES_DAEMON_SET_NAME = ResourceAttributes.K8S_DAEMONSET_NAME
KUBERNETES_JOB_UID = ResourceAttributes.K8S_JOB_UID
KUBERNETES_JOB_NAME = ResourceAttributes.K8S_JOB_NAME
KUBERNETES_CRON_JOB_UID = ResourceAttributes.K8S_CRONJOB_UID
KUBERNETES_CRON_JOB_NAME = ResourceAttributes.K8S_CRONJOB_NAME
OS_DESCRIPTION = ResourceAttributes.OS_DESCRIPTION
OS_TYPE = ResourceAttributes.OS_TYPE
OS_VERSION = ResourceAttributes.OS_VERSION
PROCESS_PID = ResourceAttributes.PROCESS_PID
PROCESS_PARENT_PID = ResourceAttributes.PROCESS_PARENT_PID
PROCESS_EXECUTABLE_NAME = ResourceAttributes.PROCESS_EXECUTABLE_NAME
PROCESS_EXECUTABLE_PATH = ResourceAttributes.PROCESS_EXECUTABLE_PATH
PROCESS_COMMAND = ResourceAttributes.PROCESS_COMMAND
PROCESS_COMMAND_LINE = ResourceAttributes.PROCESS_COMMAND_LINE
PROCESS_COMMAND_ARGS = ResourceAttributes.PROCESS_COMMAND_ARGS
PROCESS_OWNER = ResourceAttributes.PROCESS_OWNER
PROCESS_RUNTIME_NAME = ResourceAttributes.PROCESS_RUNTIME_NAME
PROCESS_RUNTIME_VERSION = ResourceAttributes.PROCESS_RUNTIME_VERSION
PROCESS_RUNTIME_DESCRIPTION = ResourceAttributes.PROCESS_RUNTIME_DESCRIPTION
SERVICE_NAME = ResourceAttributes.SERVICE_NAME
SERVICE_NAMESPACE = ResourceAttributes.SERVICE_NAMESPACE
SERVICE_INSTANCE_ID = ResourceAttributes.SERVICE_INSTANCE_ID
SERVICE_VERSION = ResourceAttributes.SERVICE_VERSION
TELEMETRY_SDK_NAME = ResourceAttributes.TELEMETRY_SDK_NAME
TELEMETRY_SDK_VERSION = ResourceAttributes.TELEMETRY_SDK_VERSION
TELEMETRY_AUTO_VERSION = ResourceAttributes.TELEMETRY_AUTO_VERSION
TELEMETRY_SDK_LANGUAGE = ResourceAttributes.TELEMETRY_SDK_LANGUAGE


class Resource:
    """A Resource is an immutable representation of the entity producing telemetry as Attributes.

    Note:
        Attribute values are expected not to be mutated after ``Resource``
        creation. ``Resource.__hash__`` lazily caches the computed hash, so
        mutating nested mutable values (such as mappings) in place is
        unsupported and can leave the cached hash stale.
    """

    _attributes: BoundedAttributes
    _schema_url: str
    _schema_url_conflict: bool
    _hash: int | None

    def __init__(self, attributes: Attributes, schema_url: str | None = None):
        # Immutable set to true so attributes cannot be added or removed after creation.
        self._attributes = BoundedAttributes(attributes=attributes, immutable=True)
        if schema_url is None:
            schema_url = ""
        self._schema_url = schema_url
        self._schema_url_conflict = False
        self._hash = None

    @staticmethod
    def create(
        attributes: Attributes | None = None,
        schema_url: str | None = None,
    ) -> "Resource":
        """Creates a new `Resource` from attributes.

        `ResourceDetector` instances should not call this method.

        Args:
            attributes: Optional zero or more key-value pairs.
            schema_url: Optional URL pointing to the schema

        Returns:
            The newly-created Resource.
        """

        if not attributes:
            attributes = {}

        resource = get_aggregated_resources(_build_resource_detectors(), _DEFAULT_RESOURCE).merge(
            Resource(attributes, schema_url)
        )

        if not resource.attributes.get(SERVICE_NAME, None):
            default_service_name = "unknown_service"
            if sys.executable:
                default_service_name += f":{os.path.basename(sys.executable)}"
            resource = resource.merge(Resource({SERVICE_NAME: default_service_name}, schema_url))
        return resource

    @staticmethod
    def get_empty() -> "Resource":
        """Return the shared resource that carries no attributes.

        Returns:
            One module-level instance with no attributes and an empty schema
            url, reused by every caller. It is immutable, so sharing it is
            safe, and merging it into another resource changes nothing.
        """
        return _EMPTY_RESOURCE

    @property
    def attributes(self) -> Attributes:
        """The attributes describing the entity.

        Returns:
            The immutable ``BoundedAttributes`` built at construction.
            Assigning into it raises ``TypeError``, so a caller that wants to
            add an attribute builds another resource and merges it.
        """
        return self._attributes

    @property
    def schema_url(self) -> str:
        """The semantic convention schema url of the attributes.

        Returns:
            The url, or the empty string when none was given and when a merge
            found two resources claiming different schema urls.
        """
        return self._schema_url

    def merge(self, other: "Resource") -> "Resource":
        """Merges this resource and an updating resource into a new `Resource`.

        If a key exists on both the old and updating resource, the value of the
        updating resource will override the old resource value. Attributes are
        always merged, regardless of `schema_url`.

        The updating resource's `schema_url` will be used only if the old
        `schema_url` is empty. If both resources have a non-empty
        `schema_url` and they differ, no common schema URL can be
        established: the merged resource's `schema_url` is cleared (set to
        the empty string). Once a resource's `schema_url` has been cleared
        this way, it stays cleared through any further merges.

        Args:
            other: The other resource to be merged.

        Returns:
            The newly-created Resource.
        """
        merged_attributes = dict(self.attributes)
        merged_attributes.update(other.attributes)

        # pylint: disable-next=protected-access
        conflict = self._schema_url_conflict or other._schema_url_conflict
        schema_url = ""
        if not conflict:
            if self.schema_url == "":
                schema_url = other.schema_url
            elif other.schema_url == "":
                schema_url = self.schema_url
            elif self.schema_url == other.schema_url:
                schema_url = other.schema_url
            else:
                conflict = True
                logger.warning(
                    "Could not find a common schema URL between %s and %s, clearing schema_url",
                    self.schema_url,
                    other.schema_url,
                )

        merged_resource = Resource(merged_attributes, schema_url)
        # pylint: disable-next=protected-access
        merged_resource._schema_url_conflict = conflict
        return merged_resource

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Resource):
            return False
        return (
            self._attributes == other._attributes
            and self._schema_url == other._schema_url
            and self._schema_url_conflict == other._schema_url_conflict
        )

    def __hash__(self) -> int:
        # The hash is lazily cached under the Resource immutability contract.
        # BoundedAttributes(immutable=True) blocks top-level changes, but nested
        # mutable values (such as mappings) are not deep-frozen; mutating them
        # in place after creation is unsupported and leaves _hash stale.
        if self._hash is None:
            self._hash = hash(
                f"{dumps(self._attributes.copy(), sort_keys=True, default=_json_default)}"
                f"|{self._schema_url}|{self._schema_url_conflict}"
            )
        return self._hash

    def to_json(self, indent: int | None = 4) -> str:
        """Serialise the resource to JSON, for a console exporter or a log line.

        Args:
            indent: The number of spaces to indent each nesting level by, as
                ``json.dumps`` takes it. Pass ``None`` for the compact
                single-line form.

        Returns:
            A JSON object with ``attributes`` and ``schema_url``. The
            conflict flag is left out, so a resource whose schema url was
            cleared by a merge renders the same as one that never had any.
        """
        return dumps(
            {
                "attributes": dict(self.attributes),
                "schema_url": self._schema_url,
            },
            indent=indent,
            default=_json_default,
        )


def _json_default(value: object) -> str:
    """Represent attribute values that `json` cannot encode natively.

    `types.AnyValue` admits `bytes`, which `json.dumps` rejects. Rendering it
    as hex keeps `to_json` readable and keeps `__hash__` working; `__eq__`
    still distinguishes `b"\x01"` from the string `"01"`, so the resulting
    hash collision is harmless.
    """
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return str(value)


_EMPTY_RESOURCE = Resource({})

_DEFAULT_RESOURCE = Resource(
    {
        TELEMETRY_SDK_LANGUAGE: "python",
        TELEMETRY_SDK_NAME: "opentelemetry",
        TELEMETRY_SDK_VERSION: _OPENTELEMETRY_SDK_VERSION,
    }
)


_service_instance_id: str | None = None
_service_instance_id_pid: int | None = None
_service_instance_id_lock = threading.Lock()


class ResourceDetector(abc.ABC):
    """Source of resource attributes read from the surrounding environment.

    Args:
        raise_on_error: What to do when ``detect`` raises or runs past the
            per-detector timeout. ``False``, the default, logs a warning and
            contributes no attributes. ``True`` lets the exception out of
            ``get_aggregated_resources``, which fails the construction of the
            whole resource.
    """

    def __init__(self, raise_on_error: bool = False) -> None:
        self.raise_on_error = raise_on_error

    @abc.abstractmethod
    def detect(self) -> "Resource":
        """Don't call `Resource.create` here to avoid an infinite loop, instead instantiate `Resource` directly

        Returns:
            A resource holding whatever this detector found. Return an empty
            resource rather than raising when there is nothing to report.

        Raises:
            NotImplementedError: Always, on this base.
        """
        raise NotImplementedError()

    # pylint: disable-next=no-self-use
    def is_process_dependent(self) -> bool:
        """Return whether this detector depends on the current process identity.

        Process dependent detectors may return resource attributes that become
        stale after a process identity change, such as :func:`os.fork`.
        Detectors returning ``True`` should be re-run after such changes so the
        resulting :class:`Resource` describes the current process.

        Returns:
            ``True`` if this detector should be re-run after process identity
            changes otherwise ``False``.
        """
        return False


class OTELResourceDetector(ResourceDetector):
    """Reads the resource attributes the operator put in the environment."""

    # pylint: disable=no-self-use
    def detect(self) -> "Resource":
        """Read ``OTEL_RESOURCE_ATTRIBUTES`` and ``OTEL_SERVICE_NAME``.

        Returns:
            A resource holding every pair that parsed. It is empty when
            neither variable is set.
        """
        env_resources_items = parse_string_env_var(OTEL_RESOURCE_ATTRIBUTES)
        env_resource_map: dict[str, AnyValue] = {}

        if env_resources_items:
            for item in env_resources_items.split(","):
                try:
                    key, value = item.split("=", maxsplit=1)
                except ValueError as exc:
                    logger.warning(
                        "Invalid key value resource attribute pair %s: %s",
                        item,
                        exc,
                    )
                    continue
                # The spec requires "," and "=" to be percent encoded in keys
                # as well as values, so both are decoded.
                key_url_decoded = parse.unquote(key.strip())
                value_url_decoded = parse.unquote(value.strip())
                env_resource_map[key_url_decoded] = value_url_decoded

        service_name = parse_string_env_var(OTEL_SERVICE_NAME)
        if service_name:
            env_resource_map[SERVICE_NAME] = service_name
        return Resource(env_resource_map)


class ProcessResourceDetector(ResourceDetector):
    """Detect process resource attributes.

    Args:
        raise_on_error: Raise errors from detection instead of logging them.
        include_command_args: Include ``process.command_args`` and
            ``process.command_line``. These attributes can contain sensitive
            command-line values, so they are excluded by default.
    """

    def __init__(
        self,
        raise_on_error: bool = False,
        *,
        include_command_args: bool = False,
    ) -> None:
        super().__init__(raise_on_error=raise_on_error)
        self._include_command_args = include_command_args

    # pylint: disable=no-self-use
    def is_process_dependent(self) -> bool:
        """Report that these attributes go stale after a fork.

        Returns:
            ``True`` always. ``process.pid`` and ``process.parent_pid``
            describe the process that ran the detector, so a provider re-runs
            this detector in the child after a fork.
        """
        return True

    def detect(self) -> "Resource":
        """Collect the runtime, the process ids and the command.

        Returns:
            A resource with the ``process.*`` attributes that this
            interpreter could report.
        """
        _runtime_version = ".".join(
            map(
                str,
                (
                    sys.version_info[:3]
                    if sys.version_info.releaselevel == "final" and not sys.version_info.serial
                    else sys.version_info
                ),
            )
        )
        _process_pid = os.getpid()
        # Use sys.orig_argv, which preserves the original arguments received
        # by the interpreter. This correctly captures ``python -m <module>``
        # invocations where sys.argv is rewritten to the resolved module path
        # and the ``-m <module>`` information is lost. Only read argv[0] by
        # default because full command arguments are opt-in.
        _process_command = sys.orig_argv[0] if sys.orig_argv else ""
        executable = sys.executable or ""
        resource_info: dict[str, AnyValue] = {
            PROCESS_RUNTIME_DESCRIPTION: sys.version,
            PROCESS_RUNTIME_NAME: sys.implementation.name,
            PROCESS_RUNTIME_VERSION: _runtime_version,
            PROCESS_PID: _process_pid,
            PROCESS_EXECUTABLE_NAME: os.path.basename(executable),
            PROCESS_EXECUTABLE_PATH: executable,
            PROCESS_COMMAND: _process_command,
        }
        if self._include_command_args:
            _process_argv = list(sys.orig_argv)
            resource_info[PROCESS_COMMAND_LINE] = " ".join(_process_argv)
            resource_info[PROCESS_COMMAND_ARGS] = _process_argv

        if hasattr(os, "getppid"):
            # pypy3 does not have getppid()
            resource_info[PROCESS_PARENT_PID] = os.getppid()

        if psutil is not None:
            process = psutil.Process()
            username = process.username()
            resource_info[PROCESS_OWNER] = username

        return Resource(resource_info)  # type: ignore


class OsResourceDetector(ResourceDetector):
    """Detect os resources based on `Operating System conventions <https://opentelemetry.io/docs/specs/semconv/resource/os/>`_."""

    def detect(self) -> "Resource":
        """Returns a resource with with ``os.type`` and ``os.version``.

        Python's platform library
        ~~~~~~~~~~~~~~~~~~~~~~~~~

        To grab this information, Python's ``platform`` does not return what a
        user might expect it to. Below is a breakdown of its return values in
        different operating systems.

        .. code-block:: python
            :caption: Linux

            >>> platform.system()
            'Linux'
            >>> platform.release()
            '6.5.0-35-generic'
            >>> platform.version()
            '#35~22.04.1-Ubuntu SMP PREEMPT_DYNAMIC Tue May  7 09:00:52 UTC 2'

        .. code-block:: python
            :caption: MacOS

            >>> platform.system()
            'Darwin'
            >>> platform.release()
            '23.0.0'
            >>> platform.version()
            'Darwin Kernel Version 23.0.0: Fri Sep 15 14:42:57 PDT 2023; root:xnu-10002.1.13~1/RELEASE_ARM64_T8112'

        .. code-block:: python
            :caption: Windows

            >>> platform.system()
            'Windows'
            >>> platform.release()
            '2022Server'
            >>> platform.version()
            '10.0.20348'

        .. code-block:: python
            :caption: FreeBSD

            >>> platform.system()
            'FreeBSD'
            >>> platform.release()
            '14.1-RELEASE'
            >>> platform.version()
            'FreeBSD 14.1-RELEASE releng/14.1-n267679-10e31f0946d8 GENERIC'

        .. code-block:: python
            :caption: Solaris

            >>> platform.system()
            'SunOS'
            >>> platform.release()
            '5.11'
            >>> platform.version()
            '11.4.0.15.0'


        Returns:
            A resource with ``os.type`` lower cased, and ``os.version`` taken
            from ``platform.release`` on most systems but from
            ``platform.version`` on Windows and on Solaris, where the release
            string is not the version number a reader expects. ``SunOS`` is
            reported as ``solaris`` to match the semantic conventions.
        """

        os_type = platform.system().lower()
        os_version = platform.release()

        # See docstring
        if os_type == "windows":
            os_version = platform.version()
        # Align SunOS with conventions
        elif os_type == "sunos":
            os_type = "solaris"
            os_version = platform.version()

        return Resource(
            {
                OS_TYPE: os_type,
                OS_VERSION: os_version,
            }
        )


# Non-privileged machine id sources per the semantic conventions:
# https://opentelemetry.io/docs/specs/semconv/resource/host/#non-privileged-machine-id-lookup
_LINUX_MACHINE_ID_PATHS = ("/etc/machine-id", "/var/lib/dbus/machine-id")
_BSD_HOSTID_PATH = "/etc/hostid"
_BSD_KENV_COMMAND = ("/bin/kenv", "-q", "smbios.system.uuid")
_MACOS_IOREG_COMMAND = ("/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice")
_WINDOWS_CRYPTOGRAPHY_KEY = r"SOFTWARE\Microsoft\Cryptography"
_WINDOWS_MACHINE_GUID_VALUE = "MachineGuid"
# Deliberately below get_aggregated_resources' per detector timeout so that a
# hung command still leaves time for host.name and host.arch to be returned.
_COMMAND_TIMEOUT_SECONDS = 2


def _read_machine_id_file(path: str) -> str | None:
    try:
        with open(path, encoding="utf8") as machine_id_file:
            return machine_id_file.read().strip() or None
    except OSError as exception:
        logger.debug("Failed to read %s: %s", path, exception)
        return None


def _run_command(command: tuple[str, ...]) -> str:
    """Returns the command's stdout, or "" when the source is unavailable here.

    A non-zero exit or a missing binary means this host has no machine id to
    offer.
    """
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_COMMAND_TIMEOUT_SECONDS,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as exception:
        logger.debug("Failed to run %s: %s", command[0], exception)
        return ""
    return completed.stdout


def _get_linux_machine_id() -> str | None:
    for path in _LINUX_MACHINE_ID_PATHS:
        machine_id = _read_machine_id_file(path)
        if machine_id:
            return machine_id
    return None


def _get_bsd_machine_id() -> str | None:
    return _read_machine_id_file(_BSD_HOSTID_PATH) or _run_command(_BSD_KENV_COMMAND).strip() or None


def _get_macos_machine_id() -> str | None:
    for line in _run_command(_MACOS_IOREG_COMMAND).splitlines():
        # The line looks like: `    "IOPlatformUUID" = "AAAAAAAA-BBBB-..."`
        key, separator, value = line.partition("=")
        if not separator or key.strip().strip('"') != "IOPlatformUUID":
            continue

        machine_id = value.strip().strip('"')
        if machine_id:
            return machine_id
    return None


def _get_windows_machine_id() -> str | None:
    if winreg is None:
        logger.debug("winreg is unavailable, cannot detect %s", HOST_ID)
        return None
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE,
        _WINDOWS_CRYPTOGRAPHY_KEY,
        access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ) as key:
        machine_guid, _ = winreg.QueryValueEx(key, _WINDOWS_MACHINE_GUID_VALUE)
    return str(machine_guid) if machine_guid else None


def _get_host_id() -> str | None:
    system = platform.system()
    if system == "Linux":
        return _get_linux_machine_id()
    if system == "Darwin":
        return _get_macos_machine_id()
    if system == "Windows":
        return _get_windows_machine_id()
    if system == "DragonFly" or system.endswith("BSD"):
        return _get_bsd_machine_id()
    logger.debug("Unsupported OS type for %s detection: %s", HOST_ID, system)
    return None


class _HostResourceDetector(ResourceDetector):  # type: ignore[reportUnusedClass]
    """
    The HostResourceDetector detects the hostname, architecture and host id
    attributes.

    ``host.id`` is the non-privileged machine id described by the `Host resource
    conventions <https://opentelemetry.io/docs/specs/semconv/resource/host/>`_,
    and is omitted when it cannot be determined. A failed lookup does not
    prevent ``host.name`` and ``host.arch`` from being detected unless
    ``raise_on_error=True``.
    """

    def detect(self) -> "Resource":
        resource_info: dict[str, AnyValue] = {
            HOST_NAME: socket.gethostname(),
            HOST_ARCH: platform.machine(),
        }

        # A failed host id lookup must not cost the caller the attributes above,
        # so it is guarded here rather than relying on the handling in
        # get_aggregated_resources: detect() is also called directly.
        try:
            if host_id := _get_host_id():
                resource_info[HOST_ID] = host_id
        # pylint: disable=broad-exception-caught
        except Exception as exception:
            logger.warning("Failed to detect %s: %s", HOST_ID, exception)
            if self.raise_on_error:
                raise

        return Resource(resource_info)


class ServiceInstanceIdResourceDetector(ResourceDetector):
    """Detects service.instance.id as a random UUID v4.

    Per the OpenTelemetry specification, SDKs SHOULD generate a random v1/v4
    UUID for service.instance.id to uniquely identify each service instance.
    The ID is shared across all detector instances within the same process and
    regenerated automatically when the process PID changes (e.g. after a fork).

    Note: because this detector is process dependent, providers refresh it
    automatically after a fork and merge the newly detected value on top of
    the existing resource. This means that if a user explicitly sets
    `service.instance.id` (e.g. via OTEL_RESOURCE_ATTRIBUTES or
    Resource.create(attributes=...)), that value will be overwritten with a
    newly generated UUID the next time the process forks. This differs from
    Resource.create(), which does preserve user supplied overrides.
    """

    def is_process_dependent(self) -> bool:
        """Report that the instance id has to be redrawn after a fork.

        Returns:
            ``True`` always. Two processes sharing one ``service.instance.id``
            would be indistinguishable to a backend, so a provider re-runs
            this detector in the child.
        """
        return True

    def detect(self) -> "Resource":
        """Return the instance id of this process, drawing one if needed.

        Returns:
            A resource holding ``service.instance.id`` as the string form of
            a version 4 UUID.
        """
        # pylint: disable-next=global-statement
        global _service_instance_id, _service_instance_id_pid
        with _service_instance_id_lock:
            current_pid = os.getpid()
            if _service_instance_id is None or _service_instance_id_pid != current_pid:
                _service_instance_id = str(uuid.uuid4())
                _service_instance_id_pid = current_pid
            instance_id = _service_instance_id
        return Resource({SERVICE_INSTANCE_ID: instance_id})


def _build_resource_detectors() -> list["ResourceDetector"]:
    """Returns the ordered list of resource detectors to use for Resource.create.

    Fast path: if no extra detectors are configured, returns only the two
    built-in detectors without scanning entry_points.

    "service_instance" (ServiceInstanceIdResourceDetector) is prepended unless
    it is explicitly configured. "otel" (OTELResourceDetector) is last so
    that OTEL_RESOURCE_ATTRIBUTES and OTEL_SERVICE_NAME take highest merge
    priority, but an explicit position in
    OTEL_EXPERIMENTAL_RESOURCE_DETECTORS is respected for either name.
    """
    configured_detector_names = [
        name.strip()
        for name in parse_string_env_var(OTEL_EXPERIMENTAL_RESOURCE_DETECTORS, default="").split(",")
        if name.strip()
    ]
    default_detector_names = [] if "service_instance" in configured_detector_names else ["service_instance"]
    detector_names: list[str] = list(dict.fromkeys(default_detector_names + configured_detector_names + ["otel"]))

    # Fast path: only the two built-in detectors — no entry_points scan needed.
    if detector_names == ["service_instance", "otel"]:
        return [ServiceInstanceIdResourceDetector(), OTELResourceDetector()]

    # pylint: disable=import-outside-toplevel
    from opentelemetry.util._importlib_metadata import (  # noqa: PLC0415
        entry_points,  # type: ignore[reportUnknownVariableType]
    )

    if "*" in detector_names:
        registered = set(
            name
            for name in entry_points(group="opentelemetry_resource_detector").names  # type: ignore[reportUnknownArgumentType]
            if name != "otel"
        )
        expansion = sorted(registered - set(detector_names))
        idx = detector_names.index("*")
        detector_names = detector_names[:idx] + expansion + detector_names[idx + 1 :]

    detectors: list[ResourceDetector] = []
    for name in detector_names:
        try:
            detectors.append(
                next(
                    iter(
                        entry_points(
                            group="opentelemetry_resource_detector",
                            name=name,
                        )  # type: ignore[reportUnknownArgumentType]
                    )
                ).load()()
            )
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception(
                "Failed to load resource detector '%s', skipping",
                name,
            )
    return detectors


def _get_process_dependent_resource() -> Resource:  # pyright: ignore[reportUnusedFunction]
    return get_aggregated_resources(
        [detector for detector in _build_resource_detectors() if detector.is_process_dependent()],
        Resource.get_empty(),
    )


def get_aggregated_resources(
    detectors: Sequence["ResourceDetector"],
    initial_resource: Resource | None = None,
    timeout: int = 5,
) -> "Resource":
    """Retrieves resources from detectors in the order that they were passed

    Every detector runs on a thread pool of four workers, but the results are
    merged in the order the detectors were given, so a later detector
    overrides an earlier one whatever order they finished in.

    A detector that exceeds ``timeout`` is skipped and logged at ``WARNING``
    level, unless it was built with ``raise_on_error=True``, in which case
    the error is raised and the detectors that have not started yet are
    cancelled. The pool is always joined before this function returns, so a
    detector that blocks forever blocks this call forever.

    Args:
        detectors: The detectors to run, in increasing order of priority.
        initial_resource: The resource every detected resource is merged on
            top of, which gives it the lowest priority of all. Pass ``None``
            to start from ``Resource.create()``, which runs the whole
            detection over again.
        timeout: How long to wait for each detector, in seconds. The budget
            is per detector rather than for the whole call.

    Returns:
        One resource holding the merged attributes.

    Raises:
        concurrent.futures.TimeoutError: If a detector built with
            ``raise_on_error=True`` exceeded ``timeout``.
        Exception: Whatever a detector built with ``raise_on_error=True``
            raised.
    """
    detectors_merged_resource = initial_resource or Resource.create()

    # A detector that exceeds `timeout` is skipped, but shutdown still joins
    # its worker so no threads outlive this call. A detector that blocks
    # indefinitely therefore blocks this call. `cancel_futures=True` drops
    # detectors that have not started yet if a `raise_on_error` detector raises.
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    try:
        futures = [executor.submit(detector.detect) for detector in detectors]
        for detector_ind, future in enumerate(futures):
            detector = detectors[detector_ind]
            detected_resource: Resource = _EMPTY_RESOURCE
            try:
                detected_resource = future.result(timeout=timeout)
            except concurrent.futures.TimeoutError as ex:
                if detector.raise_on_error:
                    raise ex
                logger.warning(
                    "Detector %s took longer than %s seconds, skipping",
                    detector,
                    timeout,
                )
            # pylint: disable=broad-exception-caught
            except Exception as ex:
                if detector.raise_on_error:
                    raise ex
                logger.warning("Exception %s in detector %s, ignoring", ex, detector)
            finally:
                detectors_merged_resource = detectors_merged_resource.merge(detected_resource)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    return detectors_merged_resource
