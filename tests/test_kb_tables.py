from piccolo.table import Table

from knowledge import tables


def test_nullable_columns_default_to_null():
    # Piccolo defaults a nullable Integer to 0 and Text to "", which breaks
    # foreign keys (source_id=0) and the "unset" meaning of NULL
    wrong = []
    for value in vars(tables).values():
        if isinstance(value, type) and issubclass(value, Table) and value is not Table:
            for column in value._meta.columns:
                if column._meta.null and column.default is not None:
                    wrong.append(f"{value.__name__}.{column._meta.name}")
    assert not wrong, f"Add default=None to {wrong}"
