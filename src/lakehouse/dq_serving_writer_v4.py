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

    @staticmethod
    def csv_field(value, kind):
        if value is None:
            return ""
        if kind == "BIGINT":
            value = str(int(value))
        elif kind == "DOUBLE":
            value = str(float(value))
            value = {"inf": "Infinity", "-inf": "-Infinity",
                     "nan": "NaN"}.get(value, value)
        elif kind == "BOOLEAN":
            value = "true" if bool(value) else "false"
        elif kind == "TIMESTAMP":
            if not isinstance(value, datetime):
                raise TypeError("Expected datetime")
            value = value.strftime("%Y-%m-%d %H:%M:%S.%f")
        else:
            value = str(value)
        return '"' + value.replace('"', '""') + '"'

    def _copy_rows(self, sql, rows, kinds, run_id):
        copy = self.conn.getCopyAPI().copyIn(sql)
        buffer = bytearray()
        pending = count = 0
        limit = 1024 * 1024

        def flush():
            if buffer:
                copy.writeToCopy(bytes(buffer), 0, len(buffer))
                buffer.clear()

        try:
            for row in rows:
                fields = [self.csv_field(run_id, "VARCHAR")]
                fields.extend(self.csv_field(value, kind)
                              for value, kind in zip(row, kinds, strict=True))
                data = (",".join(fields) + "\n").encode("utf-8")
                # Bound each transfer; oversized rows span multiple chunks.
                for i in range(0, len(data), limit):
                    chunk = data[i:i + limit]
                    if len(buffer) + len(chunk) > limit:
                        flush()
                    buffer.extend(chunk)
                pending += 1
                count += 1
                if pending >= self.batch_size:
                    flush()
                    pending = 0
            flush()
            if int(copy.endCopy()) != count:
                raise RuntimeError("COPY row count mismatch")
            return count
        except BaseException:
            if copy.isActive():
                copy.cancelCopy()
            raise

    def write(self, df, table, columns, kinds, run_id):
        if table not in {"findings", "issue_groups", "table_metrics"}:
            raise ValueError("Unsupported serving table")
        if len(columns) != len(kinds):
            raise ValueError("Column/type mismatch")
        names = ", ".join(("dq_run_id", *columns))
        sql = (f"COPY dq_serving.{table} ({names}) "
               "FROM STDIN WITH (FORMAT CSV, ENCODING 'UTF8')")
        rows = df.select(*columns).toLocalIterator(prefetchPartitions=False)
        return self._copy_rows(sql, rows, kinds, run_id)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()
