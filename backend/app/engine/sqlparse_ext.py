"""SQLGlot AST feature extractor for index candidate generation (FR-11, docs section 5.3)."""

from __future__ import annotations

import sqlglot
from sqlglot import exp

from app.engine.models import ColumnRef, JoinKey, OrderKey, QueryFeatures, TableRef


def _dedupe_cols(items: list[ColumnRef]) -> tuple[ColumnRef, ...]:
    seen: set[tuple[str, str]] = set()
    out: list[ColumnRef] = []
    for item in items:
        key = (item.table.lower(), item.column.lower())
        if key not in seen:
            seen.add(key)
            out.append(ColumnRef(table=key[0], column=key[1]))
    return tuple(out)


def _dedupe_orders(items: list[OrderKey]) -> tuple[OrderKey, ...]:
    seen: set[tuple[str, str]] = set()
    out: list[OrderKey] = []
    for item in items:
        key = (item.table.lower(), item.column.lower())
        if key not in seen:
            seen.add(key)
            out.append(
                OrderKey(
                    table=key[0],
                    column=key[1],
                    direction=item.direction.upper(),
                    nulls=item.nulls.upper() if item.nulls else None,
                )
            )
    return tuple(out)


def _dedupe_joins(items: list[JoinKey]) -> tuple[JoinKey, ...]:
    seen: set[tuple[str, str, str, str]] = set()
    out: list[JoinKey] = []
    for item in items:
        k1 = (
            item.left_table.lower(),
            item.left_column.lower(),
            item.right_table.lower(),
            item.right_column.lower(),
        )
        k2 = (k1[2], k1[3], k1[0], k1[1])
        if k1 not in seen and k2 not in seen:
            seen.add(k1)
            out.append(
                JoinKey(
                    left_table=k1[0],
                    left_column=k1[1],
                    right_table=k1[2],
                    right_column=k1[3],
                    join_type=item.join_type.upper(),
                )
            )
    return tuple(out)


def _resolve_column(
    col: exp.Column,
    aliases: dict[str, str],
    tables: list[TableRef],
    schema: dict[str, set[str]] | None,
) -> ColumnRef | None:
    col_name = col.name.lower()
    if not col_name:
        return None
    table_hint = col.table.lower()
    if table_hint:
        resolved = aliases.get(table_hint)
        if resolved:
            return ColumnRef(table=resolved, column=col_name)
        if any(t.name == table_hint for t in tables):
            return ColumnRef(table=table_hint, column=col_name)
        return None

    # Unqualified column
    if len(tables) == 1:
        return ColumnRef(table=tables[0].name, column=col_name)

    if schema:
        matches = [t.name for t in tables if col_name in schema.get(t.name, set())]
        if len(matches) == 1:
            return ColumnRef(table=matches[0], column=col_name)
    return None


def _is_value_expr(expr: exp.Expr) -> bool:
    """Return True if expression is a literal, parameter placeholder, or cast of one."""
    if isinstance(expr, (exp.Literal, exp.Boolean, exp.Null, exp.Parameter, exp.Placeholder)):
        return True
    if isinstance(expr, exp.Neg) and isinstance(expr.this, exp.Literal):
        return True
    if isinstance(expr, exp.Cast):
        return _is_value_expr(expr.this)
    if isinstance(expr, exp.Anonymous):
        # e.g. NOW(), CURRENT_TIMESTAMP, etc.
        return len(list(expr.find_all(exp.Column))) == 0
    return len(list(expr.find_all(exp.Column))) == 0


def _unwrap_column(expr: exp.Expr) -> exp.Column | None:
    if isinstance(expr, exp.Column):
        return expr
    if isinstance(expr, exp.Cast) and isinstance(expr.this, exp.Column):
        return expr.this
    return None


def _is_prefix_like_pattern(pattern_expr: exp.Expr) -> bool:
    """Return True when LIKE pattern is a parameter or literal without a leading wildcard."""
    if isinstance(pattern_expr, (exp.Parameter, exp.Placeholder)):
        return True
    if isinstance(pattern_expr, exp.Literal) and pattern_expr.is_string:
        text = str(pattern_expr.this)
        return bool(text) and not text.startswith("%") and not text.startswith("_")
    return False


def _order_nulls(ordered: exp.Ordered) -> str | None:
    nulls_first = ordered.args.get("nulls_first")
    if nulls_first is True:
        return "FIRST"
    if nulls_first is False:
        return "LAST"
    return None


def _walk_scope(
    select: exp.Select,
    cte_names: set[str],
    schema: dict[str, set[str]] | None,
    all_tables: list[TableRef],
    all_aliases: dict[str, str],
    equality_cols: list[ColumnRef],
    range_cols: list[ColumnRef],
    join_keys: list[JoinKey],
    order_by: list[OrderKey],
    group_by: list[ColumnRef],
    projected_cols: list[ColumnRef],
    has_limit_flag: list[bool],
) -> None:
    """Extract features from a single SELECT scope (avoiding cross-scope alias pollution)."""
    scope_tables: list[TableRef] = []
    scope_aliases: dict[str, str] = {}

    def _register_table(tbl: exp.Table) -> None:
        tname = tbl.name.lower()
        if not tname or tname in cte_names:
            return
        alias = tbl.alias.lower() if tbl.alias else None
        schema_name = tbl.db.lower() if tbl.db else None
        ref = TableRef(name=tname, alias=alias, schema_name=schema_name)
        scope_tables.append(ref)
        scope_aliases[tname] = tname
        if alias:
            scope_aliases[alias] = tname
        all_aliases[tname] = tname
        if alias:
            all_aliases[alias] = tname
        if all(existing.name != tname or existing.alias != alias for existing in all_tables):
            all_tables.append(ref)

    from_clause = select.args.get("from_") or select.args.get("from")
    if from_clause is not None:
        if isinstance(from_clause.this, exp.Table):
            _register_table(from_clause.this)
        elif isinstance(from_clause.this, exp.Subquery) and isinstance(
            from_clause.this.this, exp.Select
        ):
            _walk_scope(
                from_clause.this.this,
                cte_names,
                schema,
                all_tables,
                all_aliases,
                equality_cols,
                range_cols,
                join_keys,
                order_by,
                group_by,
                projected_cols,
                has_limit_flag,
            )

    joins = select.args.get("joins") or []
    for join in joins:
        if isinstance(join.this, exp.Table):
            _register_table(join.this)
        elif isinstance(join.this, exp.Subquery) and isinstance(join.this.this, exp.Select):
            _walk_scope(
                join.this.this,
                cte_names,
                schema,
                all_tables,
                all_aliases,
                equality_cols,
                range_cols,
                join_keys,
                order_by,
                group_by,
                projected_cols,
                has_limit_flag,
            )

    def _extract_predicate(node: exp.Expr, *, in_join_on: bool, join_type: str) -> None:
        if isinstance(node, (exp.And, exp.Or, exp.Paren)):
            if isinstance(node, exp.Paren):
                _extract_predicate(node.this, in_join_on=in_join_on, join_type=join_type)
            else:
                _extract_predicate(node.this, in_join_on=in_join_on, join_type=join_type)
                _extract_predicate(node.expression, in_join_on=in_join_on, join_type=join_type)
            return

        if isinstance(node, exp.EQ):
            left_col = _unwrap_column(node.this)
            right_col = _unwrap_column(node.expression)
            if left_col and right_col:
                lref = _resolve_column(left_col, scope_aliases, scope_tables, schema)
                rref = _resolve_column(right_col, scope_aliases, scope_tables, schema)
                if lref and rref and lref.table != rref.table:
                    join_keys.append(
                        JoinKey(
                            left_table=lref.table,
                            left_column=lref.column,
                            right_table=rref.table,
                            right_column=rref.column,
                            join_type=join_type if in_join_on else "INNER",
                        )
                    )
                return
            target_col = left_col if (left_col and _is_value_expr(node.expression)) else None
            if target_col is None and right_col and _is_value_expr(node.this):
                target_col = right_col
            if target_col is not None:
                cref = _resolve_column(target_col, scope_aliases, scope_tables, schema)
                if cref:
                    equality_cols.append(cref)
            return

        if isinstance(node, exp.In):
            col = _unwrap_column(node.this)
            if col is not None:
                cref = _resolve_column(col, scope_aliases, scope_tables, schema)
                if cref:
                    equality_cols.append(cref)
            query = node.args.get("query")
            if isinstance(query, exp.Subquery) and isinstance(query.this, exp.Select):
                _walk_scope(
                    query.this,
                    cte_names,
                    schema,
                    all_tables,
                    all_aliases,
                    equality_cols,
                    range_cols,
                    join_keys,
                    order_by,
                    group_by,
                    projected_cols,
                    has_limit_flag,
                )
            return

        if isinstance(node, (exp.LT, exp.LTE, exp.GT, exp.GTE)):
            col = _unwrap_column(node.this)
            if col is not None and _is_value_expr(node.expression):
                cref = _resolve_column(col, scope_aliases, scope_tables, schema)
                if cref:
                    range_cols.append(cref)
            else:
                rcol = _unwrap_column(node.expression)
                if rcol is not None and _is_value_expr(node.this):
                    cref = _resolve_column(rcol, scope_aliases, scope_tables, schema)
                    if cref:
                        range_cols.append(cref)
            return

        if isinstance(node, exp.Between):
            col = _unwrap_column(node.this)
            if col is not None:
                cref = _resolve_column(col, scope_aliases, scope_tables, schema)
                if cref:
                    range_cols.append(cref)
            return

        if isinstance(node, (exp.Like, exp.ILike)):
            col = _unwrap_column(node.this)
            if col is not None and _is_prefix_like_pattern(node.expression):
                cref = _resolve_column(col, scope_aliases, scope_tables, schema)
                if cref:
                    range_cols.append(cref)
            return

        if isinstance(node, exp.Exists) and isinstance(node.this, exp.Subquery):
            if isinstance(node.this.this, exp.Select):
                _walk_scope(
                    node.this.this,
                    cte_names,
                    schema,
                    all_tables,
                    all_aliases,
                    equality_cols,
                    range_cols,
                    join_keys,
                    order_by,
                    group_by,
                    projected_cols,
                    has_limit_flag,
                )
            return

        # Handle scalar subqueries inside predicates (e.g. col = (SELECT ...)).
        for sub in node.find_all(exp.Subquery):
            if isinstance(sub.this, exp.Select):
                _walk_scope(
                    sub.this,
                    cte_names,
                    schema,
                    all_tables,
                    all_aliases,
                    equality_cols,
                    range_cols,
                    join_keys,
                    order_by,
                    group_by,
                    projected_cols,
                    has_limit_flag,
                )

    for join in joins:
        on_expr = join.args.get("on")
        if on_expr is not None:
            jkind = str(join.args.get("side") or join.args.get("kind") or "INNER").upper()
            _extract_predicate(on_expr, in_join_on=True, join_type=jkind)

    where_clause = select.args.get("where")
    if where_clause is not None and where_clause.this is not None:
        _extract_predicate(where_clause.this, in_join_on=False, join_type="INNER")

    order_clause = select.args.get("order")
    if order_clause is not None:
        for ordered in order_clause.expressions:
            if not isinstance(ordered, exp.Ordered):
                continue
            col = _unwrap_column(ordered.this)
            if col is None:
                continue
            cref = _resolve_column(col, scope_aliases, scope_tables, schema)
            if cref:
                direction = "DESC" if ordered.args.get("desc") else "ASC"
                order_by.append(
                    OrderKey(
                        table=cref.table,
                        column=cref.column,
                        direction=direction,
                        nulls=_order_nulls(ordered),
                    )
                )

    group_clause = select.args.get("group")
    if group_clause is not None:
        for expr in group_clause.expressions:
            col = _unwrap_column(expr)
            if col is not None:
                cref = _resolve_column(col, scope_aliases, scope_tables, schema)
                if cref:
                    group_by.append(cref)

    for proj in select.expressions:
        if isinstance(proj, exp.Star):
            continue
        col = _unwrap_column(proj.this if isinstance(proj, exp.Alias) else proj)
        if col is not None:
            cref = _resolve_column(col, scope_aliases, scope_tables, schema)
            if cref:
                projected_cols.append(cref)

    if select.args.get("limit") is not None:
        has_limit_flag[0] = True


def _collect_selects(node: exp.Expr) -> list[exp.Select]:
    if isinstance(node, exp.Select):
        return [node]
    if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
        return _collect_selects(node.this) + _collect_selects(node.expression)
    if isinstance(node, exp.Subquery):
        return _collect_selects(node.this)
    return []


def extract(sql: str, schema: dict[str, set[str]] | None = None) -> QueryFeatures:
    """Parse PostgreSQL SQL and extract tables, predicates, joins, ORDER BY, and GROUP BY."""
    norm_schema = (
        {t.lower(): {c.lower() for c in cols} for t, cols in schema.items()}
        if schema is not None
        else None
    )
    parsed = sqlglot.parse_one(sql.strip().rstrip(";"), read="postgres")

    cte_names: set[str] = set()
    cte_selects: list[exp.Select] = []
    with_clause = parsed.args.get("with_") or parsed.args.get("with")
    if with_clause is not None:
        for cte in with_clause.expressions:
            if cte.alias:
                cte_names.add(cte.alias.lower())
            cte_selects.extend(_collect_selects(cte.this))

    all_tables: list[TableRef] = []
    all_aliases: dict[str, str] = {}
    equality_cols: list[ColumnRef] = []
    range_cols: list[ColumnRef] = []
    join_keys: list[JoinKey] = []
    order_by: list[OrderKey] = []
    group_by: list[ColumnRef] = []
    projected_cols: list[ColumnRef] = []
    has_limit_flag = [False]

    for sel in cte_selects + _collect_selects(parsed):
        _walk_scope(
            sel,
            cte_names,
            norm_schema,
            all_tables,
            all_aliases,
            equality_cols,
            range_cols,
            join_keys,
            order_by,
            group_by,
            projected_cols,
            has_limit_flag,
        )

    return QueryFeatures(
        tables=tuple(all_tables),
        aliases=all_aliases,
        equality_cols=_dedupe_cols(equality_cols),
        range_cols=_dedupe_cols(range_cols),
        join_keys=_dedupe_joins(join_keys),
        order_by=_dedupe_orders(order_by),
        group_by=_dedupe_cols(group_by),
        projected_cols=_dedupe_cols(projected_cols),
        has_limit=has_limit_flag[0],
    )
