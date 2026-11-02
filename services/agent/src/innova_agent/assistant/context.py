"""The data an item's tools read: the package, plus the item's pseudo-event when it is a
predicted-late line (rebuilt from the same selection the day's run made)."""

from datetime import date

from innova_agent.data.base import ChainData
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.predicted import select_predicted
from innova_agent.pipeline.pseudo_data import WithPseudoEvents


def item_data(data: ChainData, as_of: date, item: DayItem, options: PipelineOptions) -> ChainData:
    """`data` for an announced item; `data` wrapped with the item's pseudo-event when predicted."""
    if item.source != "predicted":
        return data
    selection = select_predicted(data, as_of, options)
    events = [s.event for s in selection.lines if int(s.event["event_id"]) == item.event_id]
    return WithPseudoEvents.build(data, events)
