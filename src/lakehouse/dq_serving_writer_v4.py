"""Bounded-memory JDBC writer for DQ serving."""

from datetime import datetime


class DriverStreamingWriter:

    def __init__(self, spark, config, batch_size=5000):
        if not 1 <= batch_size <= 10000:
            raise ValueError("Invalid JDBC batch size")

        self.jvm = spark._jvm
        self.batch_size = batch_size

        props = self.jvm.java.util.Properties()
        props.setProperty("user", config["user"])
        props.setProperty("password", config["password"])
        props.setProperty("reWriteBatchedInserts", "true")
        props.setProperty("connectTimeout", "10")

        driver = self.jvm.org.postgresql.Driver()
        self.conn = driver.connect(config["url"], props)

        if self.conn is None:
            raise RuntimeError("JDBC connection unavailable")

        self.conn.setAutoCommit(False)

    def execute(self, sql):
        stmt = self.conn.createStatement()
        try:
            stmt.execute(sql)
        finally:
            stmt.close()

    def scalar(self, sql, params=()):
        stmt = self.conn.prepareStatement(sql)
        try:
            for i, value in enumerate(params, 1):
                stmt.setString(i, str(value))

            result = stmt.executeQuery()
            try:
                if not result.next():
                    raise RuntimeError("Expected query result")
                return result.getString(1)
            finally:
                result.close()
        finally:
            stmt.close()

    def bind(self, stmt, index, value, kind):
        types = self.jvm.java.sql.Types

        if value is None:
            stmt.setNull(index, getattr(types, kind))
        elif kind == "BIGINT":
            stmt.setLong(index, int(value))
        elif kind == "DOUBLE":
            stmt.setDouble(index, float(value))
        elif kind == "BOOLEAN":
            stmt.setBoolean(index, bool(value))
        elif kind == "TIMESTAMP":
            if not isinstance(value, datetime):
                raise TypeError("Expected datetime")

            stamp = self.jvm.java.sql.Timestamp.valueOf(
                value.strftime("%Y-%m-%d %H:%M:%S.%f")
            )
            stmt.setTimestamp(index, stamp)
        else:
            stmt.setString(index, str(value))

    def insert_one(self, sql, values, kinds):
        stmt = self.conn.prepareStatement(sql)
        try:
            for i, (value, kind) in enumerate(
                zip(values, kinds, strict=True), 1
            ):
                self.bind(stmt, i, value, kind)

            return stmt.executeUpdate()
        finally:
            stmt.close()

    def write(self, df, table, columns, kinds, run_id):
        if table not in {
            "findings", "issue_groups", "table_metrics"
        }:
            raise ValueError("Unsupported serving table")

        if len(columns) != len(kinds):
            raise ValueError("Column/type mismatch")

        names = ", ".join(("dq_run_id", *columns))

        placeholders = ", ".join(
            "CAST(? AS JSONB)" if col == "evidence_json"
            else "?"
            for col in ("dq_run_id", *columns)
        )

        sql = (
            f"INSERT INTO dq_serving.{table} "
            f"({names}) VALUES ({placeholders})"
        )

        stmt = self.conn.prepareStatement(sql)
        count = 0
        pending = 0

        try:
            rows = df.select(*columns).toLocalIterator(
                prefetchPartitions=False
            )

            for row in rows:
                stmt.setString(1, run_id)

                for i, (value, kind) in enumerate(
                    zip(row, kinds, strict=True), 2
                ):
                    self.bind(stmt, i, value, kind)

                stmt.addBatch()
                pending += 1
                count += 1

                if pending >= self.batch_size:
                    stmt.executeBatch()
                    stmt.clearBatch()
                    pending = 0

            if pending:
                stmt.executeBatch()
                stmt.clearBatch()

            return count

        finally:
            stmt.close()

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()
