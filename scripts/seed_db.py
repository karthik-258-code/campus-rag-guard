"""Reset data/eduprime.db to the fixed fake seed data.

Run from the project folder:
    .venv\\Scripts\\python -m scripts.seed_db

Demo logins: students DEMO0501 to DEMO0512 (password demo-student),
teachers T01 to T03 (password demo-teacher). All data is fake.
"""

from pathlib import Path

from app.eduprime import reset

DB = Path("data/eduprime.db")

if __name__ == "__main__":
    reset(DB)
    print(f"Reset {DB} with fake demo data.")
