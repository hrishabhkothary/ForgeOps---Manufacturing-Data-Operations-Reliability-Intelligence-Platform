# ForgeOps container image (OPTIONAL deployment path).
#
# Status: written for the documented compose setup but NOT built or run during development - Docker was not
# installed on the development machine. The supported, tested path is the local Windows setup in
# docs/12_Beginner_Installation_and_Setup_Handbook.md. See docs/13_Deployment_Guide.md before using this.
#
# One image serves both processes:  python -m forgeops.cli serve-api   |   python -m forgeops.cli serve-ui
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first (cached layer), exactly the versions verified locally.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Application code. The package is used from /app (PYTHONPATH) so the project layout - alembic.ini, migrations,
# SQL catalog files, knowledge base - stays where the code expects it.
COPY alembic.ini pyproject.toml ./
COPY forgeops ./forgeops
COPY knowledge_base ./knowledge_base
COPY .streamlit ./.streamlit

RUN useradd --create-home --uid 10001 forgeops \
    && mkdir -p data/inbound logs \
    && chown -R forgeops:forgeops /app
USER forgeops

EXPOSE 8000 8501
CMD ["python", "-m", "forgeops.cli", "serve-api"]
