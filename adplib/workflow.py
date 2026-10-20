"""Source selection and worker results shared by processing and reporting."""

from dataclasses import dataclass, field
from pathlib import Path
import shlex

from astropy.table import Table


@dataclass
class DatasetResult:
    """Pickle-safe worker result; execution order is independent of product kind."""

    input_path: str | None
    input_name: str
    executions: list = field(default_factory=list)
    qa: list = field(default_factory=list)
    grouping: list = field(default_factory=list)
    source_selections: list = field(default_factory=list)

    def add_execution(self, report, *, is_group=False):
        report.update(is_group=is_group, stage=report["software_id"])
        self.executions.append(report)

    def iter_reports(self):
        yield from self.executions
        yield from self.qa
        yield from self.grouping


def iter_worker_reports(result):
    """Read named results, retaining compatibility with saved legacy tuples."""
    if isinstance(result, DatasetResult):
        yield from result.iter_reports()
    else:
        for section, reports in zip(("sofia", "sip", "qa", "group"), result):
            for report in reports:
                yield dict(report, is_group=section == "group")


def catalog_path(sopar):
    """Use the original product names and prefer the same ASCII input as SIP."""
    base = Path(sopar.output_directory) / sopar.output_filename
    return next((Path(f"{base}_cat{suffix}") for suffix in (".txt", ".xml")
                 if Path(f"{base}_cat{suffix}").is_file()), None)


def catalog_source_ids(path):
    """Read actual IDs, including gaps, without rewriting a catalogue."""
    path = Path(path)
    if path.suffix.lower() == ".xml":
        values = Table.read(path, format="votable")["id"]
    else:
        values = []
        id_column = None
        for line in path.read_text().splitlines():
            fields = (line.lstrip().lstrip("#").split()
                      if line.lstrip().startswith("#") else shlex.split(line))
            if not fields:
                continue
            if "id" in fields:
                id_column = fields.index("id")
                continue
            if line.lstrip().startswith("#"):
                continue
            if id_column is None:
                raise ValueError(f"No ID column in catalogue {path}")
            values.append(fields[id_column])
    ids = [int(value) for value in values]
    if len(set(ids)) != len(ids) or any(value <= 0 for value in ids):
        raise ValueError(f"Invalid or duplicate source IDs in catalogue {path}")
    if any(float(value) != source_id for value, source_id in zip(values, ids)):
        raise ValueError(f"Non-integer source ID in catalogue {path}")
    return ids


def grouped_source_selection(summary):
    """Replace only groups whose final IDs have a verified correspondence."""
    replaced, grouped = set(), set()
    for entry in (summary or {}).get("groups", []):
        if entry.get("status") == "matched" and entry.get("final_source_id") is not None:
            replaced.update(entry["original_ids"])
            grouped.add(entry["final_source_id"])
    return replaced, sorted(grouped)


def selected_sip_sources(requested, available):
    """Intersect the user's SIP selection with eligible IDs; keep overview intent."""
    requested = [requested] if isinstance(requested, int) else requested
    requested = [int(value) for value in requested] if requested else [-1]
    if -1 in requested:
        return list(available), True
    return [value for value in available if value in requested], 0 in requested
