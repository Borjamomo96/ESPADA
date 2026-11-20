"""Prepare archive PB/mask files on demand and retain their compressed originals."""

from contextlib import contextmanager
import gzip
import os
from pathlib import Path
import shutil
import tempfile

import numpy as np
from astropy.io import fits
import yaml

from adplib.logger import Logger


def cleanup_enabled(settings):
    """Validate the cleanup policy, including a clear migration error."""
    retired = {"remove_compressed_file", "remove_archive_mask"}.intersection(settings)
    if retired:
        raise ValueError(
            f"Remove obsolete download parameters: {', '.join(sorted(retired))}. "
            "Use remove_uncompressed_file (default: True); compressed originals "
            "are always retained."
        )
    value = settings.get("remove_uncompressed_file", True)
    if not isinstance(value, bool):
        raise ValueError("Parameter 'download_par.remove_uncompressed_file' must be of type bool.")
    return value


def load_cleanup_policy(download_path):
    """Read only the cleanup setting for local reprocessing, without using TAP."""
    path = (Path(download_path).expanduser() if download_path else
            Path(__file__).parent / "download_par.yaml")
    with path.open() as stream:
        parameters = yaml.safe_load(stream)
    return cleanup_enabled(parameters["download_par"])


@contextmanager
def atomic_output(destination):
    """Publish a complete file so concurrent datasets never see partial copies."""
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".tmp", delete=False
    ) as stream:
        temporary = Path(stream.name)
    try:
        yield temporary
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def decompress_ancillary(file_path):
    if not file_path:
        return file_path
    source = Path(file_path)
    if not source.name.endswith(".fits.gz"):
        return source
    destination = source.with_suffix("")
    if not destination.is_file():
        with atomic_output(destination) as temporary:
            with gzip.open(source, "rb") as compressed, temporary.open("wb") as output:
                shutil.copyfileobj(compressed, output)
        Logger.get_logger().info(f"Decompressed ancillary file: {destination}")
    return destination


def mask_float2int(file_path, *, raise_errors=False):
    """Reuse/create an integer mask, publishing only a complete converted file.

    By default preserve SoPar's historical contract: log conversion failures and
    return an empty string. Dataset preparation explicitly requests exceptions,
    preserving its stricter contract instead of silently dropping the mask.
    """
    source = Path(file_path)
    destination = source.with_name(source.stem + "_int" + source.suffix)
    if destination.is_file():
        Logger.get_logger().info(f"Found cached mask integer file '{destination}'")
        return destination
    try:
        with fits.open(source) as hdul:
            if hdul[0].data.dtype.kind != "f":
                return source
            data = np.round(hdul[0].data).astype(np.int16)
            with atomic_output(destination) as temporary:
                fits.PrimaryHDU(data=data, header=hdul[0].header).writeto(temporary, overwrite=True)
        Logger.get_logger().info(f"Created integer mask: {destination}")
        return destination
    except Exception as error:
        if raise_errors:
            raise
        Logger.get_logger().error(f"Mask conversion to integer failed. File: {source}. Error: {error}")
        return ""


def prepare_ancillary(primary_beam, mask):
    """Resolve PB/mask inputs for one dataset; cube/continuum paths are untouched."""
    primary_beam = decompress_ancillary(primary_beam)
    if mask:
        mask = mask_float2int(decompress_ancillary(mask), raise_errors=True)
    return primary_beam, mask


def ancillary_cleanup_candidates(datasets):
    """Record only regenerable PB/mask copies referenced through .fits.gz inputs."""
    candidates = {}
    # Explicit plain inputs must remain usable, even if another dataset names
    # their compressed counterpart. Cubes/continuum are never cleanup targets.
    protected = {Path(path).resolve() for data in datasets for path in data
                 if path and not str(path).endswith(".fits.gz")}
    for _, _, mask, _ in datasets:
        if mask and str(mask).endswith(".fits"):
            mask = Path(mask)
            protected.add(mask.with_name(mask.stem + "_int.fits").resolve())
    for _, primary_beam, mask, _ in datasets:
        for path, is_mask in ((primary_beam, False), (mask, True)):
            if not path or not str(path).endswith(".fits.gz"):
                continue
            source = Path(path)
            extracted = source.with_suffix("")
            copies = {extracted}
            if is_mask:
                copies.add(extracted.with_name(extracted.stem + "_int.fits"))
            candidates.setdefault(source, set()).update(
                copy for copy in copies if copy.resolve() not in protected
            )
    return candidates


def cleanup_ancillary(candidates):
    """Called by the parent only after all workers finish, including failed runs."""
    logger = Logger.get_logger()
    for compressed, copies in candidates.items():
        if not compressed.is_file():
            continue
        for copy in copies:
            try:
                if copy.is_file():
                    copy.unlink()
                    logger.info(f"Uncompressed ancillary file deleted: {copy}")
            except OSError as error:
                logger.warning(f"Could not remove ancillary file '{copy}': {error}")
