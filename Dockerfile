FROM python:3.12-slim AS build
WORKDIR /build
COPY README.md pyproject.toml ./
COPY src/ src/
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim
COPY --from=build /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels universal-workbook-compiler
COPY scripts/container_input.py /opt/container_input.py
USER 65532:65532
WORKDIR /tmp
ENTRYPOINT ["python", "-I", "/opt/container_input.py"]
