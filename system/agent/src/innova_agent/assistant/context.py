"""The data an item's tools read: the package, plus the item's pseudo-event when it is a
predicted-late line (rebuilt from the same selection the day's run made)."""

from datetime import date

from innova_agent.data.base import ChainData
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.predicted import select_predicted
from innova_agent.pipeline.pseudo_data import WithPseudoEvents


def item_data(data: ChainData, as_of: date, item: DayItem, options: PipelineOptions) -> ChainData:
    """`data` for an announced item; `data` wrapped with the item's pseudo-event when predicted.

    The engine tables are asked for the day's whole selection, the same list the daily run
    asked for (so `ContractData` answers from its memo instead of running the links step again,
    docs/reference/perf.md), then cut to the item's event: the links step treats every event on its
    own, so the item's rows are the same as when it is run alone (the equality test checks it)."""
    if item.source != "predicted":
        return data
    selection = select_predicted(data, as_of, options)
    shaped, links, other = data.engine_tables_for([s.event for s in selection.lines])
    keep = item.event_id
    events = [e for e in shaped if int(e["event_id"]) == keep]
    return WithPseudoEvents(
        data,
        events,
        {keep: links[keep]} if keep in links else {},
        {keep: other[keep]} if keep in other else {},
    )
