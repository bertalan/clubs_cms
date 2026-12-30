.PHONY: build up down logs shell migrate test ci superuser collectstatic demo

build:
	docker compose build

up:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f web

shell:
	docker compose exec web python manage.py shell

migrate:
	docker compose exec web python manage.py migrate

test:
	docker compose exec web pytest

ci:
	bash scripts/ci.sh

superuser:
	docker compose exec web python manage.py createsuperuser

collectstatic:
	docker compose exec web python manage.py collectstatic --noinput

# Replaces the content of the site. "make demo" only lists it, "make demo APPLY=1" does it.
demo:
	docker compose exec web python manage.py build_demo_db
	docker compose exec web python manage.py load_demo --lang en --primary --flush $(if $(APPLY),--apply)
	$(if $(APPLY),docker compose exec web python manage.py load_demo --lang it)
	$(if $(APPLY),docker compose exec web python manage.py collectstatic --noinput)

makemessages:
	docker compose exec web python manage.py makemessages -l it -l en -l de -l fr -l es

compilemessages:
	docker compose exec web python manage.py compilemessages --ignore=.venv
