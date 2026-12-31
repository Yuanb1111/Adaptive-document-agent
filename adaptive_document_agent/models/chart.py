"""Chart plan with data provenance."""

from typing import Literal

from pydantic import BaseModel, Field


ChartType = Literal["line", "bar", "horizontal_bar", "area", "pie", "scatter", "table", "stacked_bar", "stacked_percent", "doughnut"]


class ChartPlan(BaseModel):
    id: str
    title: str
    chart_type: ChartType
    available_chart_types: list[ChartType] = Field(default_factory=list)
    question: str
    observation_ids: list[str] = Field(default_factory=list)
    source_pages: list[int] = Field(default_factory=list)
    analysis_task_id: str | None = None
    x_metric: str | None = None
    y_metric: str | None = None
    x_dimension: str | None = None
    series_dimension: str | None = None
    # Explicit evidence table whose row/column labels define a composition view.
    composition_table_id: str | None = None
    # One printed part-to-whole schedule can have an explicit basis but no time axis.
    printed_schedule_id: str = Field(default="", exclude_if=lambda x: not x)
    # A part-to-whole chart needs a known denominator. Monetary compositions
    # must reference retained totals; reported percentage shares must sum to 100.
    total_observation_ids: list[str] = Field(default_factory=list)
    x_axis_title: str = "Category or period"
    y_axis_title: str = "Value"
    # A source-bound page heading can supersede a misparsed section on resume.
    # Keep pre-existing chart fingerprints unchanged until an actual repair.
    bound_measure_heading: str = Field(default="", max_length=180, exclude_if=lambda value: not value)
    # Display only. Keep the extracted period and the calculation inputs intact.
    bound_closing_dates: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    closing_change_id: str = Field(default="", exclude_if=lambda value: not value)
    show_data_labels: bool = True
