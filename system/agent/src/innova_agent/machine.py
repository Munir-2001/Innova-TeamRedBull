"""The machine profile (`MACHINE=laptop|local|silver`) and the real-data lock.

The same repo runs on the generated test fixtures (CI, tests, `MACHINE=laptop`), on the live data on
a team laptop (`MACHINE=local`) and on the live data on the data machine (`MACHINE=silver`); only
the git-ignored `.env` or `profiles/local.yaml` chooses. Every opening point asks
`ensure_allowed`:

- `laptop` (the default when unset, the safe side): only the generated test fixtures open
  (marked synthetic);
- `local`: the test fixtures open anywhere; live (or unmarked) data opens only when its path,
  with every symlink followed, lies under `REAL_DATA_ROOT` (default `~/InnovaData`) and outside
  this repo. A symlink in the root that points elsewhere is refused;
- `silver`: everything opens. `MACHINE=server` (Innova's Windows server, the data machine) is
  read as `silver` (`config.Settings`).

Windows: `_within` compares `PurePath` parts, so paths compare as Windows does: ignoring case,
with a drive letter or a UNC share as one whole part (`D:/InnovaData2` is not under
`D:/InnovaData`). `resolve()` may turn a mapped drive into its UNC path, so on MACHINE=local keep
REAL_DATA_ROOT and DATA_DIR on local drives (or both as UNC paths).

The markers:

- the contract package: `contract/MANIFEST.json` must say `"synthetic": true`
  (`contract.reader.check_package`, hence `open_contract`, `ContractData`, `open_data`);
- the v1 analytics store: the sidecar `MANIFEST.json` next to `innova_analytics.duckdb` must say
  `"synthetic": true` (written by `seed-synthetic`); a missing marker counts as real
  (`readmodel.store.DataStore`, `importer.run`);
- the nightly runner: its export's `synthetic` flag, or the package it scores; the mailbox of
  an `extract` night is asked on its own, with the same flag.

Only the manifest is read before the decision; nothing from the data itself is read or printed.

The cloud guard (`cloud_clearance`) is separate from the data lock: a cloud LLM provider
(`steps/shared/llm/haiku.py`) can only be built with the `CloudClearance` it returns, and it
returns one only when the consent setting holds a reference (a boolean-like word or a text under
6 characters is not one), the agent is in the agents the consent covers, and an API key is set.
Consent is asked on every machine and also on the test fixtures, so no setting combination sends
anything by accident.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Literal

from innova_agent.config import Settings, get_settings

Machine = Literal["laptop", "silver", "local"]
MACHINES: tuple[Machine, ...] = ("laptop", "silver", "local")
DEFAULT_MACHINE: Machine = "laptop"
MANIFEST = "MANIFEST.json"
CONTRACT_MANIFEST = Path("contract") / MANIFEST


class MachineLockError(RuntimeError):
    """This machine may not open that data: real data on MACHINE=laptop, or real data outside
    REAL_DATA_ROOT (or inside the repo) on MACHINE=local. The message names the path only,
    never a value from the data."""


def current_machine() -> Machine:
    return get_settings().machine


def repo_root(start: Path = Path(__file__)) -> Path | None:
    """The checkout this code runs from: the nearest folder holding both `steps/` and
    `system/` (`/app` in the Docker image). None when there is none."""
    for folder in Path(start).resolve().parents:
        if (folder / "steps").is_dir() and (folder / "system").is_dir():
            return folder
    return None


def _within(path: PurePath, folder: PurePath) -> bool:
    return path == folder or folder in path.parents


def under_real_root(path: Path, root: Path, repo: Path | None) -> bool:
    """True when `path`, with every symlink followed, lies under `root` (also resolved) and
    outside `repo`. A root inside the repo therefore admits nothing."""
    resolved = Path(path).expanduser().resolve()
    if repo is not None and _within(resolved, Path(repo).resolve()):
        return False
    return _within(resolved, Path(root).expanduser().resolve())


def real_data_root() -> Path:
    return Path(get_settings().real_data_root).expanduser()


def allows(machine: Machine, synthetic: bool | None, path: Path | None = None) -> bool:
    """True when `machine` may open the data at `path` whose synthetic marker is `synthetic`
    (None = no marker, which counts as real). On `local`, real data needs its path."""
    if machine == "silver" or synthetic is True:
        return True
    if machine == "local" and path is not None:
        return under_real_root(path, real_data_root(), repo_root())
    return False


def lock_message(path: Path, what: str, machine: Machine = "laptop") -> str:
    if machine == "local":
        return (
            "this machine is set up as MACHINE=local and may open real data only under "
            f"REAL_DATA_ROOT ({real_data_root()}) and outside the repo; the {what} at {path} "
            "is marked real (or carries no synthetic marker) and resolves outside that root."
        )
    return (
        "this machine is set up as MACHINE=laptop and may only open synthetic data; "
        f"the {what} at {path} is marked real (or carries no synthetic marker). "
        "Set MACHINE=silver in .env on the silver Mac."
    )


def ensure_allowed(synthetic: bool | None, path: Path, what: str = "package") -> None:
    """Raise MachineLockError when the current machine may not open this data."""
    machine = current_machine()
    if not allows(machine, synthetic, path):
        raise MachineLockError(lock_message(path, what, machine))


def read_synthetic_flag(manifest: Path) -> bool | None:
    """The `synthetic` value of a manifest: True/False, or None when the file is missing,
    unreadable or carries no boolean flag. Reads only that one field."""
    try:
        loaded = json.loads(manifest.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    flag = loaded.get("synthetic") if isinstance(loaded, dict) else None
    return flag if isinstance(flag, bool) else None


def ensure_store_allowed(data_dir: Path) -> None:
    """The v1 analytics store of `data_dir` (marker: `data_dir/MANIFEST.json`)."""
    ensure_allowed(read_synthetic_flag(Path(data_dir) / MANIFEST), Path(data_dir), "data folder")


def ensure_package_allowed(data_dir: Path) -> None:
    """The contract package of `data_dir` (marker: `data_dir/contract/MANIFEST.json`)."""
    root = Path(data_dir) / CONTRACT_MANIFEST.parent
    ensure_allowed(read_synthetic_flag(root / MANIFEST), root, "contract package")


AgentName = Literal["intake", "analysis", "email"]
AGENTS: tuple[AgentName, ...] = ("intake", "analysis", "email")
_AGENT_BY_NAME: dict[str, AgentName] = {name: name for name in AGENTS}
_CLEARANCE_TOKEN = object()
# A consent that reads like a switch is not a reference: `CLOUD_LLM_CONSENT=false` must refuse.
_CONSENT_SWITCH_WORDS = frozenset(
    {"false", "true", "0", "1", "no", "yes", "off", "on", "none", "null", "n", "y", "-"}
)
_CONSENT_MIN_LENGTH = 6


class CloudLockError(RuntimeError):
    """A cloud LLM call was refused: no consent reference (empty, a switch word or too short to
    be one), an agent the consent does not cover, or no API key. The message names the agent and
    the setting only, never a value."""


@dataclass(frozen=True)
class CloudClearance:
    """Proof that the guard let `agent` use a cloud LLM under the consent `consent` (the
    reference text, not a secret: it goes into the audit row). Only `cloud_clearance` makes
    one; any other construction raises."""

    agent: AgentName
    consent: str
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _CLEARANCE_TOKEN:
            raise CloudLockError("a cloud clearance comes only from machine.cloud_clearance")


def consented_agents(settings: Settings) -> frozenset[str]:
    """The agents named in `CLOUD_LLM_AGENTS` (comma-separated, case and spaces ignored)."""
    names = (part.strip().lower() for part in settings.cloud_llm_agents.split(","))
    return frozenset(name for name in names if name)


def cloud_clearance(agent: str, settings: Settings) -> CloudClearance:
    """The clearance for `agent` to call a cloud LLM, or `CloudLockError`. All three must hold:
    `CLOUD_LLM_CONSENT` holds the reference of the written permission (not a switch: a
    boolean-like word or a text under 6 characters is refused, so `false` does not clear),
    `agent` is in `CLOUD_LLM_AGENTS`, and `ANTHROPIC_API_KEY` is set."""
    name = _AGENT_BY_NAME.get(agent)
    if name is None:
        raise CloudLockError(f"unknown agent {agent!r}; known: {', '.join(AGENTS)}")
    consent = settings.cloud_llm_consent.strip()
    if not consent:
        raise CloudLockError(
            f"cloud LLM refused for agent {agent}: CLOUD_LLM_CONSENT is empty "
            "(set it to the reference of the written permission)"
        )
    if consent.lower() in _CONSENT_SWITCH_WORDS or len(consent) < _CONSENT_MIN_LENGTH:
        raise CloudLockError(
            f"cloud LLM refused for agent {agent}: CLOUD_LLM_CONSENT must be the reference of "
            "the written permission, not a switch (boolean-like words and anything under "
            f"{_CONSENT_MIN_LENGTH} characters are refused)"
        )
    if agent not in consented_agents(settings):
        raise CloudLockError(f"cloud LLM refused for agent {agent}: it is not in CLOUD_LLM_AGENTS")
    if not settings.anthropic_api_key.get_secret_value().strip():
        raise CloudLockError(f"cloud LLM refused for agent {agent}: ANTHROPIC_API_KEY is empty")
    return CloudClearance(name, consent, _token=_CLEARANCE_TOKEN)
