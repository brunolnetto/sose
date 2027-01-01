"""Run one commerce organization to its cutoff and write its integrated export (#1029).

The run of the declared ``commerce`` organization by
:func:`~sose.examples.organization_run.generate_organization_export` (#1078):
its five jobs are initialized from one configuration (:mod:`.config`), run one
trigger per tick up to the cutoff and exported (:mod:`.manifest`).

The run continues where the durable state stands. Every job's tick is
idempotent, and the run resumes at the first trigger some job has not
committed, so a run stopped part way (``max_triggers``, a crash) and started
again on the same persistence writes the bytes of a run that never stopped.
Without ``persistence`` the run is held in memory and cannot resume; give a
durable store (SQLite) to resume one. A store holds one run: a store whose jobs
carry other seeds is refused.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..organization_run.generate import OrganizationExport, generate_organization_export
from .config import ORGANIZATION, CommerceRunConfig, load_config
from .manifest import _check

__all__ = ["CommerceExport", "generate_commerce_export"]

_AUTO = "auto"
# The outcome of one call: the export's manifest once the cutoff is reached.
CommerceExport = OrganizationExport


def generate_commerce_export(
    config: CommerceRunConfig | Mapping[str, Any] | Path | str, output: Path | str, *,
    persistence=None, max_triggers: int | None = None, commit: str | None = _AUTO,
) -> CommerceExport:
    """Run the organization of ``config`` to its cutoff and write the export into ``output``.

    ``config`` is a :class:`~.config.CommerceRunConfig`, a mapping or a ``.toml``
    or ``.json`` file. ``max_triggers`` bounds the triggers this call runs; the
    export is written only once every job reached the cutoff. ``commit`` is the
    SOSE commit the manifest records, detected from the checkout by default.
    """
    return generate_organization_export(ORGANIZATION, load_config(config), output, persistence=persistence,
                                        max_triggers=max_triggers, commit=commit, check=_check)
