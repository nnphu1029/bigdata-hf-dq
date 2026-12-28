"""Read-only JDBC test from Spark Driver."""

import json

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def main():
    with open("/execution-plan.json", encoding="utf-8") as f:
        config = json.load(f)

    spark = create_spark_session(
        "MedHarmoniQ-JDBC-Driver-Smoke",
        profile="dq",
    )

    conn = None

    try:
        jvm = spark._jvm

        props = jvm.java.util.Properties()
        props.setProperty("user", config["user"])
        props.setProperty("password", config["password"])

        driver = jvm.org.postgresql.Driver()
        conn = driver.connect(config["url"], props)

        conn.setReadOnly(True)

        stmt = conn.createStatement()
        result = stmt.executeQuery("SELECT 1")

        assert result.next()
        assert result.getInt(1) == 1

        result.close()
        stmt.close()

        print("JDBC DRIVER CONNECTION: SUCCESS")

    finally:
        if conn is not None:
            conn.close()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
