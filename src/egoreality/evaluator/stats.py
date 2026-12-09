"""JSON values shared by evaluator inputs, judgments and results."""

type Json = None | bool | int | float | str | list[Json] | dict[str, Json]
