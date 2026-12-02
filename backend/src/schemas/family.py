from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, StringConstraints

from src.schemas.requests import Request

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
BatchId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
RunId = Annotated[str, StringConstraints(min_length=36, max_length=36)]
PairId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class BatchSealRequest(Request):
    note: Note | None = None


class PairInput(Request):
    pair_id: PairId | None = None
    sample_a: Identifier
    sample_b: Identifier
    kind: Literal["card_page", "measured"] = "measured"
    expected_same: bool | None = None
    note: Annotated[str, StringConstraints(max_length=500)] | None = None


class PairImport(Request):
    dataset_id: RunId | None = None
    pairs: Annotated[list[PairInput], Field(min_length=1, max_length=2000)]


class SelectionRequest(Request):
    dataset_id: RunId
    label: Name = "批次留验选参"
    parameters: Annotated[list[FiniteFloat], Field(max_length=64)] | None = None
    pairs: Annotated[list[PairInput], Field(max_length=2000)] = Field(default_factory=list)


class PromotionRequest(Request):
    note: Note | None = None
