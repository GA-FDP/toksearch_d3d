"""CakeSignal: CAKE equilibria and profiles, the run chosen through code_rundb.

A CAKE tree is a file named by its upload id (efit_<id>, omfit_profs_<id>),
stored in the versioned store under the real shot. CakeSignal picks the run
from the published code_rundb snapshot, then has MdsSignal resolve the store
version by the shot and open the tree at the upload id.
"""
import warnings
from collections.abc import Mapping
from typing import Iterable, Optional, Union

from toksearch import MdsSignal, MdsTreePath

from toksearch_d3d.signal import _cake_runs
from toksearch_d3d.signal._cake_runs import NoCakeRun

_TREES = {"eq": "efit", "efit": "efit",
          "prof": "omfit_profs", "omfit_profs": "omfit_profs"}

# MDSplus's errors for a tree file that is not on the search path. Matched by
# name: the local and remote transports raise them from different modules.
_MISSING_TREE = {"TreeFOPENR", "TreeFILE_NOT_FOUND"}

_REMOVED = object()


class CakeRunWarning(UserWarning):
    """A run named in run= is one the latest-run rule would have skipped."""


class CakeRunNotInVersion(LookupError):
    """The chosen run's tree is not in the store version being read."""


class CakeSignal(MdsSignal):
    #: The tag used when tag= is not given. Change it with set_default_tag().
    default_tag = "CAKE_FDP"

    def __init__(
        self,
        expression: str,
        treename: str,
        location: Optional[Union[str, MdsTreePath]] = None,
        dims: Iterable[str] = ("times",),
        data_order: Optional[Iterable[str]] = None,
        fetch_units: bool = True,
        *,
        tag: Optional[str] = None,
        run: Optional[Mapping] = None,
        cake_db_location=_REMOVED,
    ):
        """Fetch CAKE data (EFIT equilibria or OMFIT profiles) from MDSplus.

        Arguments:
            expression: The TDI expression to fetch.
            treename: "eq" (or "efit") for equilibria, "prof" (or
                "omfit_profs") for profiles.
            location: As for MdsSignal.
            dims, data_order, fetch_units: As for MdsSignal.
            tag: The CAKE tag whose runs to read, e.g. "CAKE_FDP_ida_lite".
                Defaults to CakeSignal.default_tag at construction time.
            run: {shot: IRI_ID} for shots that should read a specific run
                rather than the latest. CakeSignal.runs(shot) lists a shot's
                runs. A named run is read even when the latest-run rule would
                skip it, with a CakeRunWarning.

        Which run: by default the highest IRI_ID of the tag whose tree is not
        ignored, deleted, or shared with another run's upload. A shot with no
        such run raises NoCakeRun, naming the tags it does have. If the run's
        tree is not in the store version being read (a pinned older version,
        or a run newer than the last ingest), the read raises
        CakeRunNotInVersion rather than reading an older run.
        """
        if cake_db_location is not _REMOVED:
            raise TypeError(
                "cake_db_location was removed: CakeSignal reads the published "
                "code_rundb snapshot. Choose runs with tag= and run=.")
        try:
            tree = _TREES[treename]
        except KeyError:
            raise ValueError(
                "Invalid treename {!r}. Must be eq, efit, prof or "
                "omfit_profs".format(treename)) from None
        if run is not None and not isinstance(run, Mapping):
            raise TypeError("run= takes a {shot: IRI_ID} mapping; "
                            "CakeSignal.runs(shot) lists a shot's runs")

        super().__init__(expression, tree, location=location, dims=dims,
                         data_order=data_order, fetch_units=fetch_units,
                         device="d3d")
        self.treename = tree
        self.tag = type(self).default_tag if tag is None else str(tag)
        self.run = (None if run is None
                    else {int(s): int(i) for s, i in run.items()})

    @classmethod
    def set_default_tag(cls, tag: str) -> None:
        """Change the tag used by CakeSignals created after this call."""
        cls.default_tag = str(tag)

    @classmethod
    def runs(cls, shot: int, tag: Optional[str] = None):
        """A shot's CAKE runs, one row each, as a pandas DataFrame.

        Columns: iri_id, tag, run_date, efit, omfit_profs (upload ids),
        excluded (why the latest-run rule skips it, per tree), latest_efit and
        latest_omfit_profs (the run tag= would read for that tree).
        """
        import pandas as pd

        catalogue = _cake_runs.runs()
        chosen = {}
        rows = []
        for r in catalogue.for_shot(shot):
            if tag is not None and r.tag != tag:
                continue
            for tree in ("efit", "omfit_profs"):
                key = (r.tag, tree)
                if key not in chosen:
                    try:
                        chosen[key] = catalogue.latest(shot, r.tag, tree).iri_id
                    except NoCakeRun:
                        chosen[key] = None
            rows.append(dict(
                iri_id=r.iri_id, tag=r.tag, run_date=r.run_date,
                efit=r.efit, omfit_profs=r.omfit_profs,
                excluded=", ".join(r.excluded),
                latest_efit=chosen[(r.tag, "efit")] == r.iri_id,
                latest_omfit_profs=chosen[(r.tag, "omfit_profs")] == r.iri_id))
        return pd.DataFrame(rows, columns=[
            "iri_id", "tag", "run_date", "efit", "omfit_profs", "excluded",
            "latest_efit", "latest_omfit_profs"])

    def _spec_fields(self):
        # The run choice is part of what the signal reads. With the
        # code_rundb snapshot and the store catalog pinned (a pipeline settles
        # both, a saved snapshot records both), these fields fix the data.
        fields = super()._spec_fields()
        fields["tag"] = self.tag
        fields["run"] = (None if self.run is None
                         else {str(s): i for s, i in sorted(self.run.items())})
        return fields

    def _choose(self, shot):
        catalogue = _cake_runs.runs()
        named = (self.run or {}).get(int(shot))
        if named is None:
            return catalogue.latest(shot, self.tag, self.treename)
        run = catalogue.get(named)
        if run.shot != int(shot):
            raise NoCakeRun("run={{{}: {}}} names a run of shot {}".format(
                shot, named, run.shot))
        if run.upload_id(self.treename) is None:
            raise NoCakeRun("CAKE run {} has no {} upload".format(
                named, self.treename))
        if not run.eligible(self.treename):
            warnings.warn(
                "reading CAKE run {} for shot {} although the latest-run rule "
                "skips it: {}".format(named, shot, ", ".join(run.excluded)),
                CakeRunWarning, stacklevel=3)
        return run

    def gather(self, shot, version=None, snapshot=None):
        run = self._choose(shot)
        upload = run.upload_id(self.treename)
        try:
            return super().gather(shot, version=version, snapshot=snapshot,
                                  tree_shot=upload)
        except Exception as exc:
            if type(exc).__name__ not in _MISSING_TREE:
                raise
            raise CakeRunNotInVersion(
                "{}_{} (CAKE run {}, tag {!r}) is not in the store version "
                "read for shot {} (version={!r}, snapshot={!r}). It was "
                "uploaded after that version was minted, or has not reached "
                "the origin yet (or the tree path is wrong: check location=). "
                "Read a newer version, or pick an older run "
                "with run={{{}: <IRI_ID>}}; CakeSignal.runs({}) lists them."
                .format(self.treename, upload, run.iri_id, run.tag, shot,
                        version, snapshot, shot, shot)) from exc
