"""
models.py
---------
Structured response models. Every MCP tool returns JSON shaped by one of
these models so Copilot Studio can parse results reliably instead of
guessing at free-text.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ToolError(BaseModel):
    ok: bool = False
    error: str
    error_type: str = "EpmApiError"
    detail: Optional[Any] = None


class ApplicationSummary(BaseModel):
    ok: bool = True
    application: str
    plan_types: List[str] = Field(default_factory=list)
    raw: Dict[str, Any] = Field(default_factory=dict)


class DimensionList(BaseModel):
    ok: bool = True
    plan_type: str
    dimensions: List[str] = Field(default_factory=list)
    raw: Dict[str, Any] = Field(default_factory=dict)


class HierarchyResponse(BaseModel):
    ok: bool = True
    plan_type: str
    dimension: str
    hierarchy: List[Dict[str, Any]] = Field(default_factory=list)


class MemberList(BaseModel):
    ok: bool = True
    dimension: str
    parent: Optional[str] = None
    members: List[Dict[str, Any]] = Field(default_factory=list)


class FinanceDataPoint(BaseModel):
    account: Optional[str] = None
    entity: Optional[str] = None
    department: Optional[str] = None
    product: Optional[str] = None
    project: Optional[str] = None
    site: Optional[str] = None
    period: Optional[str] = None
    year: Optional[str] = None
    scenario: Optional[str] = None
    version: Optional[str] = None
    value: Optional[float] = None


class QueryFinanceDataResponse(BaseModel):
    ok: bool = True
    plan_type: str
    scenario: str
    version: str
    year: str
    period: Optional[str] = None
    data: List[FinanceDataPoint] = Field(default_factory=list)


class FormDataResponse(BaseModel):
    ok: bool = True
    form_name: str
    data: Dict[str, Any] = Field(default_factory=dict)


class ScenarioAssumptionsProposal(BaseModel):
    ok: bool = True
    requires_confirmation: bool = True
    scenario: str
    version: str
    year: str
    revenue_change_pct: Optional[float] = None
    hiring_freeze_month: Optional[str] = None
    discretionary_opex_change_pct: Optional[float] = None
    validated: bool = False
    message: str


class WriteConfirmationResult(BaseModel):
    ok: bool = True
    scenario: str
    version: str
    written: bool
    job_id: Optional[str] = None
    detail: Optional[Dict[str, Any]] = None


class RunRuleResponse(BaseModel):
    ok: bool = True
    rule_name: str
    job_id: Optional[str] = None
    initial_status: Optional[str] = None
    detail: Dict[str, Any] = Field(default_factory=dict)


class JobStatusResponse(BaseModel):
    ok: bool = True
    job_id: str
    status: str
    is_terminal: bool
    is_success: bool
    detail: Dict[str, Any] = Field(default_factory=dict)


class VarianceLineItem(BaseModel):
    dimension: str
    member: str
    base_value: float
    compare_value: float
    variance: float
    variance_pct: Optional[float] = None


class CompareScenariosResponse(BaseModel):
    ok: bool = True
    base_scenario: str
    comparison_scenario: str
    year: str
    account: str
    base_value: Optional[float] = None
    comparison_value: Optional[float] = None
    variance: Optional[float] = None
    variance_pct: Optional[float] = None
    top_contributors: List[VarianceLineItem] = Field(default_factory=list)
