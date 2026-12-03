import re
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Union
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SupportedEventType = Literal["issues", "pull_request"]

SupportedOperator = Literal[
    "contains",
    "equals",
    "not_equals",
    "starts_with",
    "ends_with",
    "gt",
    "gte",
    "lt",
    "lte",
    "regex_match",
    "in_list",
    "is_true",
    "is_false",
]

SupportedActionType = Literal[
    "add_label",
    "create_comment",
    "send_slack",
    "ast_security_scan",
    "ai_pr_review",
    "auto_label_semantic",
]

NUMERIC_OPERATORS = frozenset({"gt", "gte", "lt", "lte"})
BOOLEAN_OPERATORS = frozenset({"is_true", "is_false"})
ACTIONS_REQUIRING_VALUE = frozenset({"add_label", "create_comment", "send_slack"})
MAX_REGEX_PATTERN_LENGTH = 200
ACTION_VALUE_MAX_LENGTHS = {
    "add_label": 100,
    "create_comment": 10000,
    "send_slack": 4000,
    "ast_security_scan": 500,
    "ai_pr_review": 500,
    "auto_label_semantic": 500,
}


class RuleCondition(BaseModel):
    """Single validated rule condition."""
    model_config = ConfigDict(extra="forbid")

    field: str = Field(..., min_length=1, max_length=128)
    operator: SupportedOperator
    value: Optional[Union[str, int, float, bool, List[Union[str, int, float]]]] = None

    @field_validator("field")
    @classmethod
    def validate_field(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Condition field cannot be empty.")
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", cleaned):
            raise ValueError("Condition field contains invalid characters.")
        return cleaned

    @model_validator(mode="after")
    def validate_operator_value(self) -> "RuleCondition":
        if self.operator in BOOLEAN_OPERATORS:
            return self

        if self.value is None:
            raise ValueError(f"Condition operator '{self.operator}' requires a value.")

        if self.operator in NUMERIC_OPERATORS:
            if isinstance(self.value, bool):
                raise ValueError(f"Numeric operator '{self.operator}' requires a numeric value.")
            try:
                float(self.value)  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Numeric operator '{self.operator}' requires a numeric value."
                ) from exc
        elif self.operator == "in_list":
            if not isinstance(self.value, list) or len(self.value) == 0:
                raise ValueError("Operator 'in_list' requires a non-empty list value.")
        elif self.operator == "regex_match":
            if not isinstance(self.value, str) or not self.value.strip():
                raise ValueError("Operator 'regex_match' requires a non-empty pattern string.")
            if len(self.value) > MAX_REGEX_PATTERN_LENGTH:
                raise ValueError(
                    f"Regex pattern exceeds maximum length of {MAX_REGEX_PATTERN_LENGTH} characters."
                )
            try:
                re.compile(self.value)
            except re.error as exc:
                raise ValueError(f"Invalid regular expression: {exc}") from exc
        else:
            if isinstance(self.value, list):
                raise ValueError(f"Operator '{self.operator}' does not accept a list value.")
            if isinstance(self.value, str) and not self.value.strip():
                raise ValueError(f"Operator '{self.operator}' requires a non-empty value.")

        return self


class CompositeRuleCondition(BaseModel):
    """Composite rule condition combining multiple sub-conditions with all/any."""
    model_config = ConfigDict(extra="forbid")

    match: Literal["all", "any"] = "all"
    rules: List[RuleCondition] = Field(..., min_length=1, max_length=20)


class EmptyRuleCondition(BaseModel):
    """Empty condition matching all events for the selected event_type."""
    model_config = ConfigDict(extra="forbid")


class RuleAction(BaseModel):
    """Validated automation rule action."""
    model_config = ConfigDict(extra="forbid")

    type: SupportedActionType
    value: Optional[str] = None

    @model_validator(mode="after")
    def validate_action_value(self) -> "RuleAction":
        max_len = ACTION_VALUE_MAX_LENGTHS[self.type]
        if self.type in ACTIONS_REQUIRING_VALUE:
            if self.value is None or not self.value.strip():
                raise ValueError(f"Action '{self.type}' requires a non-empty value.")
            self.value = self.value.strip()
            if len(self.value) > max_len:
                raise ValueError(
                    f"Action '{self.type}' value exceeds maximum length of {max_len} characters."
                )
        else:
            if self.value is not None:
                self.value = self.value.strip()
                if len(self.value) > max_len:
                    raise ValueError(
                        f"Action '{self.type}' value exceeds maximum length of {max_len} characters."
                    )
            else:
                self.value = ""
        return self


class RuleCreate(BaseModel):
    """Payload to create or update an automation rule."""
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=255)
    event_type: SupportedEventType
    conditions: Union[CompositeRuleCondition, RuleCondition, EmptyRuleCondition] = Field(
        default_factory=EmptyRuleCondition
    )
    actions: List[RuleAction] = Field(..., min_length=1, max_length=10)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Rule name cannot be empty.")
        return cleaned


class RuleResponse(BaseModel):
    """Schema representing rule detail responses."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    name: str
    event_type: str
    conditions: Dict[str, Any]
    actions: List[Dict[str, Any]]
    is_active: bool
    created_at: datetime
    updated_at: datetime
