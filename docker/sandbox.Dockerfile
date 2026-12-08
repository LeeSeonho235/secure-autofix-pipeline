# 패치 검증용 샌드박스 이미지.
# 컨테이너는 --network none 으로 실행되므로, 테스트에 필요한 의존성은 이미지에 미리 설치해야 한다.
# 대상 프로젝트에 맞게 requirements 를 추가해서 빌드하세요:
#   docker build -f docker/sandbox.Dockerfile --build-arg REQUIREMENTS="pytest pytest-timeout requests" -t secure-autofix-sandbox:py312 .
FROM python:3.12-slim

ARG REQUIREMENTS="pytest pytest-timeout"
RUN pip install --no-cache-dir ${REQUIREMENTS} \
 && useradd --uid 1000 --create-home sandbox

USER 1000:1000
WORKDIR /workspace
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
