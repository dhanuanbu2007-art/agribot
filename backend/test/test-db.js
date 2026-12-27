require("dotenv").config({
  path: require("path").resolve(__dirname, "../.env")
});
console.log(
  "DATABASE_URL loaded:",
  Boolean(process.env.DATABASE_URL)
);
const { Pool } = require("pg");

const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
  ssl: {
    rejectUnauthorized: false
  }
});

async function testDatabase() {
  try {
    const result = await pool.query(
      "SELECT NOW()"
    );

    console.log("Database Connected Successfully!");
    console.log(result.rows);

    const count = await pool.query(
      "SELECT COUNT(*) FROM agricultural_documents"
    );

    console.log("Total Documents:", count.rows[0].count);

  } catch (error) {
    console.log("Database Connection Failed!");
    console.log(error.message);

  } finally {
    await pool.end();
  }
}

testDatabase();