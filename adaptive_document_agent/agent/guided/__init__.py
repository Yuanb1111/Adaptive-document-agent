"""Research guided by a user-selected outline, independent of PDF type."""
from importlib.resources import files

from adaptive_document_agent.models.outline import ReportOutline


def available_outlines():
    root = files("adaptive_document_agent").joinpath("skills")
    return {folder.name: ReportOutline.model_validate_json(folder.joinpath("outline.json").read_bytes())
            for folder in root.iterdir() if folder.is_dir() and folder.joinpath("outline.json").is_file()}


def load_outline(name):
    choices = available_outlines()
    if name not in choices:
        raise ValueError("Unknown research outline")
    return choices[name]
