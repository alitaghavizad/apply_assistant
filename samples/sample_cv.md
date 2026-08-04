# Alex Rivera

Berlin, Germany · alex.rivera@example.com · +49 30 1234 5678
github.com/example-alex · linkedin.com/in/example-alex

## Summary

Backend engineer with 6 years building data-heavy Python services. Comfortable owning a
system end to end: schema design, API, deployment, on-call. Most recent work was on billing
infrastructure processing ~4M events a day.

## Experience

### Senior Backend Engineer — Nordwind Logistics GmbH (Berlin)
*March 2022 – present*

- Rebuilt the shipment-pricing service (Python, FastAPI, PostgreSQL); cut p95 latency from
  820 ms to 140 ms and removed a nightly batch job entirely.
- Designed the event pipeline (Kafka → ClickHouse) that now backs all operational dashboards;
  ~4M events/day, 30-day retention.
- Introduced contract tests between six internal services, which took integration-related
  incidents from roughly two a month to two in the last year.
- Mentored three junior engineers; two have since been promoted.

### Backend Engineer — Kestrel Analytics (Remote, UK)
*July 2019 – February 2022*

- Built the ingestion layer for a customer-analytics product (Python, Celery, Redis, Postgres).
- Migrated the reporting database from MySQL to PostgreSQL with under 15 minutes of downtime.
- Wrote the company's first load-testing harness (Locust); it caught a connection-pool bug that
  would have taken down the largest customer's onboarding.

### Junior Developer — Studio Halcyon (Manchester, UK)
*September 2018 – June 2019*

- Django and Vue work on client projects; shipped four sites end to end.

## Education

**BSc Computer Science, 2:1 — University of Manchester, 2015–2018**
Dissertation on approximate nearest-neighbour search for image retrieval.

## Skills

Python (expert), SQL, Go (working knowledge), TypeScript
FastAPI, Django, Celery, Kafka, ClickHouse, PostgreSQL, Redis
Docker, Kubernetes, Terraform, GitHub Actions, AWS (ECS, RDS, S3)
Testing: pytest, contract testing, load testing

## Languages

English (native), German (B2, working proficiency), Spanish (conversational)

## Other

- Maintainer of `pgquery-lint`, a small open-source Postgres query linter (~600 stars).
- Wrote up the ClickHouse migration on the company engineering blog.
