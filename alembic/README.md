# Database migrations

`alembic upgrade head` is run at bot startup. The first revision creates the
initial tables from `nexus.database.models.Base.metadata`. Add later schema
changes as new Alembic revisions and preserve every revision already deployed.

To create a new revision after installing the development dependencies:

```bash
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```
