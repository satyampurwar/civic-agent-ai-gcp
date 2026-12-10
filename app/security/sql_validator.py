"""Fail-closed validation of model-generated BigQuery SQL (spec §9.1).

Accepts one simple aggregate SELECT over the authorized serving view. Every
AST node must be on an allowlist; anything unknown is rejected. CTEs,
subqueries, joins, set operations and window functions are not enabled yet.
IAM (Data Viewer on the serving dataset only) is the independent second
defense.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

ALLOWED_DATASET = "serving"
ALLOWED_VIEW = "request_analytics"
ALLOWED_COLUMNS = frozenset(
    {
        "unique_key",
        "created_date",
        "closed_date",
        "agency",
        "complaint_type",
        "borough",
        "status",
        "snapshot_id",
    }
)
MAX_SQL_CHARS = 4000
MAX_NODES = 400
DEFAULT_MAX_ROWS = 100

_STRUCTURE = (
    exp.Select,
    exp.From,
    exp.Where,
    exp.Group,
    exp.Having,
    exp.Order,
    exp.Ordered,
    exp.Limit,
    exp.Alias,
    exp.TableAlias,
    exp.Identifier,
    exp.Column,
    exp.Table,
    exp.Literal,
    exp.Boolean,
    exp.Null,
    exp.Paren,
    exp.Distinct,
)
_OPERATORS = (
    exp.And,
    exp.Or,
    exp.Not,
    exp.EQ,
    exp.NEQ,
    exp.GT,
    exp.GTE,
    exp.LT,
    exp.LTE,
    exp.Like,
    exp.In,
    exp.Between,
    exp.Is,
    exp.Neg,
    exp.Add,
    exp.Sub,
    exp.Mul,
    exp.Div,
)
_FUNCTIONS = (
    exp.Count,
    exp.CountIf,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.AnyValue,
    exp.ApproxQuantiles,
    exp.Upper,
    exp.Lower,
    exp.Trim,
    exp.Coalesce,
    exp.If,
    exp.Round,
    exp.SafeDivide,
    exp.Date,
    exp.DatetimeDiff,
    exp.DatetimeTrunc,
    exp.Extract,
)
_ALLOWED_TYPES = _STRUCTURE + _OPERATORS + _FUNCTIONS
_DATE_PARTS = frozenset(
    {"MINUTE", "HOUR", "DAY", "DAYOFWEEK", "WEEK", "MONTH", "YEAR", "DATE"}
)
_CAST_TYPES = frozenset(
    {
        exp.DataType.Type.DATE,
        exp.DataType.Type.TIMESTAMP,  # BigQuery DATETIME in sqlglot's model
        exp.DataType.Type.DATETIME,
        exp.DataType.Type.BIGINT,
        exp.DataType.Type.DOUBLE,
        exp.DataType.Type.TEXT,
        exp.DataType.Type.VARCHAR,
    }
)


class SqlRejected(ValueError):
    """Raised with a stable reason code; never includes unauthorized object names."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _check_special(node: exp.Expression) -> bool:
    """Nodes allowed only in one position. Returns True if `node` was handled."""
    parent = node.parent
    if isinstance(node, exp.Star):
        if not isinstance(parent, exp.Count):
            raise SqlRejected("star_not_allowed")
        return True
    if isinstance(node, exp.Var):
        if not isinstance(parent, exp.DatetimeDiff | exp.DatetimeTrunc | exp.Extract):
            raise SqlRejected("unsupported_construct:Var")
        if node.name.upper() not in _DATE_PARTS:
            raise SqlRejected("date_part_not_allowed")
        return True
    if isinstance(node, exp.Bracket):
        if not isinstance(node.this, exp.ApproxQuantiles):
            raise SqlRejected("unsupported_construct:Bracket")
        return True
    if isinstance(node, exp.Cast):
        if node.to.this not in _CAST_TYPES:
            raise SqlRejected("cast_type_not_allowed")
        return True
    if isinstance(node, exp.DataType):
        if not isinstance(parent, exp.Cast):
            raise SqlRejected("unsupported_construct:DataType")
        return True
    return False


def _check_table(table: exp.Table, project_id: str) -> None:
    if (
        table.catalog != project_id
        or table.db != ALLOWED_DATASET
        or table.name != ALLOWED_VIEW
        or not isinstance(table.this, exp.Identifier)
    ):
        raise SqlRejected("table_not_allowed")
    if any(table.args.get(k) for k in ("joins", "laterals", "pivots", "version")):
        raise SqlRejected("unsupported_construct:Table")


def _enforce_limit(select: exp.Select, max_rows: int) -> exp.Select:
    limit = select.args.get("limit")
    if limit is None:
        return select.limit(max_rows)
    value = limit.expression
    if not (isinstance(value, exp.Literal) and value.is_int):
        raise SqlRejected("limit_not_literal")
    if int(value.this) > max_rows:
        return select.limit(max_rows)
    return select


def validate_readonly_sql(
    sql: str, project_id: str, max_rows: int = DEFAULT_MAX_ROWS
) -> str:
    """Return canonical SQL for one allowed SELECT, or raise SqlRejected."""
    if not sql or len(sql) > MAX_SQL_CHARS:
        raise SqlRejected("too_long" if sql else "empty")
    try:
        statements = [s for s in sqlglot.parse(sql, read="bigquery") if s is not None]
    except SqlglotError as exc:
        raise SqlRejected("parse_error") from exc
    if len(statements) != 1:
        raise SqlRejected("not_single_statement")
    select = statements[0]
    if not isinstance(select, exp.Select):
        raise SqlRejected("not_select")
    if select.args.get("kind") or select.args.get("into"):
        raise SqlRejected("unsupported_construct:Select")
    if not select.args.get("from_"):
        raise SqlRejected("missing_from")

    nodes = list(select.walk())
    if len(nodes) > MAX_NODES:
        raise SqlRejected("too_complex")
    aliases = {a.alias for a in select.expressions if isinstance(a, exp.Alias)}
    tables = []
    for node in nodes:
        if isinstance(node, exp.Select) and node is not select:
            raise SqlRejected("subquery_not_allowed")
        if _check_special(node):
            continue
        if type(node) not in _ALLOWED_TYPES:
            if isinstance(node, exp.Anonymous):
                raise SqlRejected("function_not_allowed")
            raise SqlRejected(f"unsupported_construct:{type(node).__name__}")
        if isinstance(node, exp.Table):
            tables.append(node)
        elif isinstance(node, exp.Column):
            if node.args.get("db") or node.args.get("catalog"):
                raise SqlRejected("column_qualifier_not_allowed")
            if node.table and node.table not in {ALLOWED_VIEW, _table_alias(select)}:
                raise SqlRejected("column_qualifier_not_allowed")
            if node.name not in ALLOWED_COLUMNS and node.name not in aliases:
                raise SqlRejected("column_not_allowed")

    if len(tables) != 1:
        raise SqlRejected("table_not_allowed")
    _check_table(tables[0], project_id)
    select = _enforce_limit(select, max_rows)
    return select.sql(dialect="bigquery", identify=True, comments=False)


def _table_alias(select: exp.Select) -> str:
    table = select.args["from_"].this
    return table.alias if isinstance(table, exp.Table) else ""
