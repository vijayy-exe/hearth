# make check before a commit, make release for the files of a release. Nothing here uploads anything.
.PHONY: check test live audit sbom release

check:
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run mypy
	uv run pytest -q

test:
	uv run pytest -q

live:
	uv run pytest -q -m live

audit:
	uv audit --frozen

sbom:
	mkdir -p dist
	uv export --quiet --frozen --no-dev --no-emit-project --format cyclonedx1.5 -o dist/hearth.cdx.json

release: check audit sbom
	rm -f dist/hearth-*
	uv build --quiet
	cd dist && for f in hearth-*; do shasum -a 256 "$$f" > "$$f.sha256"; done
	ls -l dist
