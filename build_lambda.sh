#!/bin/bash
# filepath: build_lambda.sh

set -e

# -------------------------
# Defaults
# -------------------------
BUILD="true"
DEPLOY="true"
FUNCTION_NAME=""   # no default: must be given explicitly (never a Sweet Vanilla function)
TEST_FUNCTION_NAME=""
AWS_REGION="ca-central-1"
SYNC_ENV="false"
ENV_ACTION=""
STAGE="both"
APPROVE_PROD=""
ARCH=""                    # x86_64 | arm64; empty = read from the target function(s)
LAMBDA_PYTHON="3.15"       # runtime of both functions (Phase 3 record 3.5)
COMPILE="true"             # true | auto | false: ship precompiled bytecode (see "Precompile" below). Default true: a build that cannot compile fails.
KEEP_SOURCES="false"       # true | false: keep the .py files next to the bytecode (default false: ship .pyc only, smaller zip)
SMOKE="true"               # true | false: invoke GET /api/health on each function right after its deploy

# -------------------------
# Argument parsing
# Supports named flags:
#   --build true|false         (default: true) — pass false to skip packaging entirely.
#                               Implies no deploy (there's no zip to deploy). Env sync
#                               (--env_action) still runs independently of this flag.
#   --deploy true|false        (default: true)
#   --stage test|prod|both     (default: both) — which function(s) to deploy the built
#                               package to. "test" deploys to --test_func_name only,
#                               "prod" deploys to --func_name only (still gated by
#                               approval, see below), "both" runs test then prod.
#   --func_name <name>         (required to deploy or sync env)     — PROD function name
#   --test_func_name <name>    (default: test-<func_name>)
#   --region <region>          (default: ca-central-1)              — shared by both stages
#   --approve_prod true|false  (default: unset — interactive prompt)
#       Gates BOTH the prod code deploy AND the prod env var sync (--env_action) —
#       whichever of the two is actually requested in this invocation. One approval
#       decision covers both, so an env-only run (--deploy false --env_action push
#       --stage prod) still requires it. The test deploy/sync never prompts — it's
#       the disposable target.
#       true    Approve prod action(s) without prompting (e.g. CI).
#       false   Skip prod action(s) without prompting (e.g. CI dry runs).
#       unset   Prompt interactively: type "yes" to proceed, anything else skips it.
#   --arch x86_64|arm64        (default: read from the target function(s); x86_64 for a
#                               build-only run). Dependencies are installed as Linux
#                               wheels for Python $LAMBDA_PYTHON on this architecture,
#                               never for the build machine (Phase 3 record 3.D3).
#                               When deploying, every target function must have this
#                               architecture and runtime python$LAMBDA_PYTHON.
#   --keep_sources true|false  (default: false) — when bytecode was compiled, the .py files are removed from the
#                               zip: only .pyc ships (Python imports sourceless .pyc next to where the .py was).
#                               Smaller zip; tracebacks lose source lines. Ignored with --compile false.
#   --smoke true|false         (default: true) — after each deploy, invoke GET /api/health on that function
#                               (API Gateway v2 / function-URL event through Mangum) and fail the script if it
#                               does not answer 200 {"status":"ok"}. Catches a broken import at once.
#   --compile true|auto|false  (default: true) — ship precompiled bytecode (.pyc) for the app and every
#                               dependency next to the sources. Lambda's /var/task is read-only, so without
#                               this Python recompiles every module on EVERY cold start (measured on the
#                               full dependency set: import about 2.7 s without, about 1.2 s with).
#                               The bytecode must come from the Lambda runtime's own Python ($LAMBDA_PYTHON):
#                               it is built with python$LAMBDA_PYTHON on PATH, else in the public AWS Lambda
#                               image for that runtime if docker is available. auto: do that, and if neither
#                               exists warn and ship sources only (still correct, only slower to start);
#                               true (default): fail instead; false: sources only.
#                               Bytecode does not depend on the CPU (x86_64 or arm64): it depends only on the
#                               Python version. After compiling, every .pyc is checked against that version's
#                               magic number and for the unchecked-hash flag. The Linux x86-64 part is
#                               guaranteed separately: dependencies are installed as manylinux wheels for --arch
#                               (read from the target function) and every .so is checked as ELF for that arch.
#   --sync_env true|false      (default: false) — legacy alias for --env_action push|skip
#   --env_action <mode>        (default: skip, or push if --sync_env true)
#       push         Merge the stage's env file into Lambda's env vars — local values win
#                     on conflict, remote-only keys are preserved. Full "match local" sync.
#       add-missing  Only add keys present in the env file but missing on Lambda. They are
#                     added with an EMPTY placeholder value (not the local value) so
#                     secrets aren't pushed blind — fill them in via the console after.
#       diff         Show every key that differs between the env file and Lambda and
#                     prompt, per key, which value to keep (local / remote / skip), or
#                     type a brand-new value that is written to BOTH the env file and
#                     Lambda. Nothing is written until you confirm at the end.
#       skip         Do not touch Lambda env vars (default).
#     Runs once per stage selected via --stage. Prod syncs from .env, gated by the
#     same --approve_prod decision as the prod code deploy (see above); test syncs
#     from .env.test if it exists, else falls back to .env (with a warning, since
#     .env alone won't carry a test-specific TABLE_PREFIX) — never gated.
#
# Also supports legacy positional args for backwards compatibility:
#   ./build_lambda.sh [deploy] [func_name] [region]
#   (legacy form always targets --stage prod, to preserve old single-function behavior)
# -------------------------
POSITIONAL=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --build)           BUILD="$2";             shift 2 ;;
    --deploy)           DEPLOY="$2";            shift 2 ;;
    --compile)          COMPILE="$2";           shift 2 ;;
    --smoke)            SMOKE="$2";             shift 2 ;;
    --keep_sources)     KEEP_SOURCES="$2";      shift 2 ;;
    --stage)            STAGE="$2";             shift 2 ;;
    --func_name)        FUNCTION_NAME="$2";     shift 2 ;;
    --test_func_name)   TEST_FUNCTION_NAME="$2";shift 2 ;;
    --region)            AWS_REGION="$2";        shift 2 ;;
    --approve_prod)      APPROVE_PROD="$2";      shift 2 ;;
    --sync_env)          SYNC_ENV="$2";          shift 2 ;;
    --env_action)        ENV_ACTION="$2";        shift 2 ;;
    --arch)              ARCH="$2";              shift 2 ;;
    --*)
      echo "❌ Unknown flag: $1" >&2
      echo "Usage: $0 [--build true|false] [--deploy true|false] [--stage test|prod|both] [--func_name <name>] [--test_func_name <name>] [--region <region>] [--approve_prod true|false] [--env_action push|add-missing|diff|skip] [--arch x86_64|arm64]" >&2
      exit 1
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done

# Apply legacy positional args only when no named flags were used for those params.
# Legacy invocations always meant "the one prod function" — pin STAGE to prod so
# old callers (scripts, muscle memory) don't suddenly also deploy to a test function.
if [[ ${#POSITIONAL[@]} -ge 1 ]]; then DEPLOY="${POSITIONAL[0]}"; STAGE="prod"; fi
if [[ ${#POSITIONAL[@]} -ge 2 ]]; then FUNCTION_NAME="${POSITIONAL[1]}"; fi
if [[ ${#POSITIONAL[@]} -ge 3 ]]; then AWS_REGION="${POSITIONAL[2]}"; fi

# --build false implies no deploy (checked again below); work it out here so the
# function-name check only fires when something will actually touch AWS.
if [ "$BUILD" != "true" ]; then WILL_DEPLOY="false"; else WILL_DEPLOY="$DEPLOY"; fi
WILL_SYNC_ENV="false"
if [[ -n "$ENV_ACTION" && "$ENV_ACTION" != "skip" ]] || [[ -z "$ENV_ACTION" && "$SYNC_ENV" == "true" ]]; then
  WILL_SYNC_ENV="true"
fi

if [[ "$WILL_DEPLOY" == "true" || "$WILL_SYNC_ENV" == "true" ]]; then
  if [[ -z "$FUNCTION_NAME" ]]; then
    echo "❌ --func_name is required to deploy or sync env vars (there is no default function)." >&2
    echo "   Build only: $0 --deploy false" >&2
    exit 1
  fi
fi

if [[ -z "$TEST_FUNCTION_NAME" && -n "$FUNCTION_NAME" ]]; then
  TEST_FUNCTION_NAME="test-${FUNCTION_NAME}"
fi

# Never deploy to or change Sweet Vanilla's functions from this repo.
for fn in "$FUNCTION_NAME" "$TEST_FUNCTION_NAME"; do
  case "$fn" in
    sw-db-lambda|test-sw-db-lambda)
      echo "❌ Refusing to target Sweet Vanilla's function '$fn' from nahoana-tenant-db." >&2
      exit 1
      ;;
  esac
done

case "$STAGE" in
  test|prod|both) ;;
  *)
    echo "❌ Invalid --stage: $STAGE (must be test|prod|both)" >&2
    exit 1
    ;;
esac

# --sync_env is a legacy alias — only applied when --env_action wasn't explicitly set
if [[ -z "$ENV_ACTION" ]]; then
  if [[ "$SYNC_ENV" == "true" ]]; then
    ENV_ACTION="push"
  else
    ENV_ACTION="skip"
  fi
fi

# --build false implies no deploy — there's no package to deploy without a build
if [ "$BUILD" != "true" ] && [ "$DEPLOY" = "true" ]; then
  echo "⚠️  --build false forces deploy off (no package to deploy)"
  DEPLOY="false"
fi

# -------------------------
# Target platform (Phase 3 record 3.D3). One zip goes to every target
# function, so they must all share one architecture and the runtime this
# build targets. Read-only AWS calls; nothing is changed here.
# -------------------------
case "$ARCH" in
  ""|x86_64|arm64) ;;
  *) echo "❌ Invalid --arch: $ARCH (must be x86_64|arm64)" >&2; exit 1 ;;
esac

if [ "$BUILD" = "true" ]; then
  TARGETS=()
  if [ "$DEPLOY" = "true" ]; then
    { [ "$STAGE" = "test" ] || [ "$STAGE" = "both" ]; } && TARGETS+=("$TEST_FUNCTION_NAME")
    { [ "$STAGE" = "prod" ] || [ "$STAGE" = "both" ]; } && TARGETS+=("$FUNCTION_NAME")
  fi
  for fn in "${TARGETS[@]}"; do
    read -r fn_arch fn_runtime < <(aws lambda get-function-configuration \
      --function-name "$fn" --region "$AWS_REGION" \
      --query '[Architectures[0], Runtime]' --output text) \
      || { echo "❌ Could not read the configuration of '$fn'" >&2; exit 1; }
    if [ "$fn_runtime" != "python$LAMBDA_PYTHON" ]; then
      echo "❌ '$fn' runs '$fn_runtime'; this build targets python$LAMBDA_PYTHON" >&2
      exit 1
    fi
    if [ -z "$ARCH" ]; then
      ARCH="$fn_arch"
    elif [ "$fn_arch" != "$ARCH" ]; then
      echo "❌ '$fn' is $fn_arch but the build targets $ARCH (one zip goes to every target function)" >&2
      exit 1
    fi
  done
  if [ -z "$ARCH" ]; then
    ARCH="x86_64"
    echo "ℹ️  Build only, no --arch: targeting x86_64 (both functions' architecture, 3.D3)"
  fi
fi

# pip and the compiled-file names say aarch64 where Lambda says arm64.
if [ "$ARCH" = "arm64" ]; then PIP_ARCH="aarch64"; else PIP_ARCH="$ARCH"; fi
PY_TAG="cp${LAMBDA_PYTHON/./}"

echo "🚀 Building Lambda package..."
echo "   build=$BUILD | deploy=$DEPLOY | stage=$STAGE | func_name=$FUNCTION_NAME | test_func_name=$TEST_FUNCTION_NAME | region=$AWS_REGION | env_action=$ENV_ACTION | target=python$LAMBDA_PYTHON/$ARCH"

if [ "$BUILD" = "true" ]; then
  # -------------------------
  # Clean previous build
  # -------------------------
  rm -rf lambda_package lambda_deploy.zip

  # -------------------------
  # Create package folder
  # -------------------------
  mkdir lambda_package

  # -------------------------
  # Install dependencies
  # -------------------------
  # Linux wheels for Lambda's Python, never the build machine's. Binary only:
  # if a compiled dependency has no wheel for this Python and architecture,
  # pip fails here instead of shipping something that breaks on cold start.
  pip3 install --no-cache-dir -r requirements-prod.txt -t lambda_package \
    --python-version "$LAMBDA_PYTHON" \
    --implementation cp \
    --abi "$PY_TAG" \
    --platform "manylinux2014_${PIP_ARCH}" \
    --platform "manylinux_2_28_${PIP_ARCH}" \
    --only-binary=:all:

  # -------------------------
  # Copy source files
  # -------------------------
  cp -r src lambda_package/
  cp quart_app.py lambda_package/

  # -------------------------
  # REMOVE unwanted files
  # -------------------------
  echo "🧹 Cleaning package..."

  find lambda_package -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
  find lambda_package -type f -name "*.pyc" -delete
  find lambda_package -type f -name "*.pyo" -delete
  find lambda_package -type f -name ".DS_Store" -delete
  find lambda_package -type f -name "*.log" -delete
  find lambda_package -type d -name "__MACOSX" -exec rm -rf {} + 2>/dev/null || true

  # Strip all dist-info and data directories — pip metadata, not needed at runtime
  find lambda_package -type d -name "*.dist-info" -exec rm -rf {} + 2>/dev/null || true
  find lambda_package -type d -name "*.data" -exec rm -rf {} + 2>/dev/null || true

  # boto3/botocore are provided by the Lambda runtime — strip them if a transitive
  # dependency pulled them back in, to keep the zip small.
  rm -rf lambda_package/boto3 lambda_package/botocore lambda_package/s3transfer lambda_package/quart_cors

  # -------------------------
  # Check every compiled file targets Lambda (3.D3)
  # -------------------------
  if [ "$PIP_ARCH" = "aarch64" ]; then ELF_ARCH="aarch64"; else ELF_ARCH="x86-64"; fi
  BAD=()
  while IFS= read -r -d '' f; do
    name="$(basename "$f")"
    case "$f" in
      *.libs/*) name="" ;;                                 # bundled C library: ELF check only
    esac
    case "$name" in
      "") ;;
      *.abi3.so) ;;                                        # stable ABI: any 3.x
      *.cpython-${LAMBDA_PYTHON/./}-${PIP_ARCH}-linux-gnu.so) ;;
      *) BAD+=("$f (name)"); continue ;;
    esac
    desc="$(file -b "$f")"
    if [[ "$desc" != ELF* || "$desc" != *"$ELF_ARCH"* ]]; then
      BAD+=("$f ($desc)")
    fi
  done < <(find lambda_package \( -name "*.so" -o -name "*.so.*" -o -name "*.dylib" -o -name "*.pyd" \) -type f -print0)
  if [ ${#BAD[@]} -gt 0 ]; then
    echo "❌ Compiled files not built for python$LAMBDA_PYTHON on Linux $ARCH:" >&2
    printf '   %s\n' "${BAD[@]}" >&2
    exit 1
  fi
  echo "🔍 Compiled files checked: all python$LAMBDA_PYTHON / Linux $ARCH"

  # -------------------------
  # Precompile (cold start)
  # -------------------------
  # Bytecode in __pycache__ next to each source, "unchecked-hash" so Python trusts it without
  # comparing file times (a zip extraction does not keep them). A pyc made by another Python
  # version is ignored by the interpreter (it falls back to the source), so a wrong compiler can
  # only cost speed, never correctness; this step still insists on the runtime's own version.
  if [ "$COMPILE" != "false" ]; then
    COMPILED="no"
    if command -v "python$LAMBDA_PYTHON" >/dev/null 2>&1; then
      "python$LAMBDA_PYTHON" -m compileall -q -j 0 -b --invalidation-mode unchecked-hash lambda_package && COMPILED="yes"
    elif command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
      docker run --rm --entrypoint python -v "$PWD/lambda_package:/pkg" "public.ecr.aws/lambda/python:$LAMBDA_PYTHON" \
        -m compileall -q -j 0 -b --invalidation-mode unchecked-hash /pkg && COMPILED="yes"
    fi
    if [ "$COMPILED" = "yes" ]; then
      # Every .pyc must carry the runtime's magic number and be unchecked-hash (flags == 1).
      if command -v "python$LAMBDA_PYTHON" >/dev/null 2>&1; then PYC_PY="python$LAMBDA_PYTHON"; PYC_DOCKER=""; else PYC_PY="python"; PYC_DOCKER="yes"; fi
      PYC_CHECK='import importlib.util,pathlib,sys
magic=importlib.util.MAGIC_NUMBER; bad=[]; n=0
for f in pathlib.Path(sys.argv[1]).rglob("*.pyc"):
    n+=1; h=f.read_bytes()[:8]
    if h[:4]!=magic or int.from_bytes(h[4:8],"little")!=1: bad.append(str(f))
print(n, len(bad)); sys.exit(1 if bad else 0)'
      if [ -n "$PYC_DOCKER" ]; then
        docker run --rm --entrypoint python -v "$PWD/lambda_package:/pkg" "public.ecr.aws/lambda/python:$LAMBDA_PYTHON" -c "$PYC_CHECK" /pkg >/dev/null \
          || { echo "❌ Some .pyc do not match the python$LAMBDA_PYTHON runtime (magic number / unchecked-hash)" >&2; exit 1; }
      else
        "$PYC_PY" -c "$PYC_CHECK" lambda_package >/dev/null \
          || { echo "❌ Some .pyc do not match the python$LAMBDA_PYTHON runtime (magic number / unchecked-hash)" >&2; exit 1; }
      fi
      if [ "$KEEP_SOURCES" != "true" ]; then
        # -b wrote each module as <name>.pyc beside its <name>.py: drop the sources (data files stay).
        find lambda_package -type f -name "*.py" -delete
        echo "✂️  Sources removed: only bytecode ships ($(find lambda_package -name '*.py' | wc -l | tr -d ' ') .py left)"
      fi
      echo "⚡ Precompiled bytecode for python$LAMBDA_PYTHON added ($(find lambda_package -name '*.pyc' | wc -l | tr -d ' ') files)"
    elif [ "$COMPILE" = "true" ]; then
      echo "❌ --compile true, but neither python$LAMBDA_PYTHON nor a running docker was found to build bytecode for the runtime" >&2
      exit 1
    else
      echo "⚠️  No python$LAMBDA_PYTHON or docker here: shipping sources only (every cold start recompiles; install python$LAMBDA_PYTHON or start docker, or pass --compile false to silence this)" >&2
    fi
  fi

  # -------------------------
  # Zip package
  # -------------------------
  echo "📦 Creating zip..."

  cd lambda_package
  zip -r -X ../lambda_deploy.zip . > /dev/null
  cd ..

  echo "📦 Package size:"
  du -sh lambda_deploy.zip
  du -sh lambda_package

  echo "✅ Build complete: lambda_deploy.zip ready"
else
  echo "ℹ️  Skipping build (pass --build true or omit to build)"
fi

# -------------------------
# Deploy helper — pushes the already-built zip to one function and waits
# for the update to finish before returning.
# -------------------------
deploy_to_function() {
  local func_name="$1"
  echo "🚀 Deploying to Lambda function: $func_name (region: $AWS_REGION)..."
  aws lambda update-function-code \
    --function-name "$func_name" \
    --zip-file fileb://lambda_deploy.zip \
    --region "$AWS_REGION" \
    --output text \
    --query 'FunctionArn'

  echo "⏳ Waiting for function update to complete..."
  aws lambda wait function-updated \
    --function-name "$func_name" \
    --region "$AWS_REGION"
  echo "✅ Function update confirmed: $func_name"
  smoke_test_function "$func_name"
}

# Invoke GET /api/health through the function's own handler (API Gateway v2 / function-URL event).
smoke_test_function() {
  local func_name="$1"
  [ "$SMOKE" = "true" ] || return 0
  local out; out="$(mktemp)"
  local event='{"version":"2.0","rawPath":"/api/health","rawQueryString":"","headers":{"host":"smoke.local"},"requestContext":{"http":{"method":"GET","path":"/api/health","sourceIp":"127.0.0.1","protocol":"HTTP/1.1","userAgent":"build_lambda-smoke"},"stage":"$default"},"isBase64Encoded":false}'
  if ! aws lambda invoke --function-name "$func_name" --region "$AWS_REGION" \
        --cli-binary-format raw-in-base64-out --payload "$event" "$out" >/dev/null 2>&1 \
     || ! python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); b=json.loads(r.get("body") or "{}"); sys.exit(0 if r.get("statusCode")==200 and b.get("status")=="ok" else 1)' "$out"; then
    echo "❌ Smoke test failed on $func_name (GET /api/health did not return 200 ok). Response:" >&2
    head -c 600 "$out" >&2; echo >&2
    rm -f "$out"; exit 1
  fi
  rm -f "$out"
  echo "🩺 Smoke test passed on $func_name (GET /api/health = 200)"
}

# -------------------------
# Sync helper — pushes one env file to one function's Lambda env vars.
# -------------------------
sync_env_for_function() {
  local func_name="$1"
  local env_file="$2"
  if [ "$ENV_ACTION" = "skip" ]; then
    return
  fi
  if [ -f "$env_file" ]; then
    echo "🔧 Syncing env vars for $func_name from $env_file (mode: $ENV_ACTION)..."
    python3 "$(dirname "$0")/scripts/sync_lambda_env.py" "$ENV_ACTION" "$func_name" "$AWS_REGION" "$env_file"
  else
    echo "⚠️  No $env_file file found — skipping env var sync for $func_name"
  fi
}

DEPLOYED_TEST="false"
DEPLOYED_PROD="false"

# -------------------------
# Step 1 — Test deploy (always automatic, never prompts — disposable target)
# -------------------------
if [ "$DEPLOY" = "true" ] && { [ "$STAGE" = "test" ] || [ "$STAGE" = "both" ]; }; then
  deploy_to_function "$TEST_FUNCTION_NAME"
  DEPLOYED_TEST="true"
elif [ "$STAGE" = "test" ] || [ "$STAGE" = "both" ]; then
  echo "ℹ️  Skipping test deploy (pass --deploy true or omit to deploy)"
fi

# -------------------------
# Step 2 — Prod: code deploy AND env sync are both gated behind the SAME
# approval decision, resolved once here. A prod code deploy and a prod env
# var push are both "touch production" actions — neither should slip
# through un-approved just because it rode along with the other, or because
# only --env_action was requested with --deploy false.
# -------------------------
PROD_NEEDS_DEPLOY="false"
[ "$DEPLOY" = "true" ] && { [ "$STAGE" = "prod" ] || [ "$STAGE" = "both" ]; } && PROD_NEEDS_DEPLOY="true"

PROD_NEEDS_ENV_SYNC="false"
[ "$ENV_ACTION" != "skip" ] && { [ "$STAGE" = "prod" ] || [ "$STAGE" = "both" ]; } && PROD_NEEDS_ENV_SYNC="true"

PROD_APPROVED="false"
if [ "$PROD_NEEDS_DEPLOY" = "true" ] || [ "$PROD_NEEDS_ENV_SYNC" = "true" ]; then
  case "$APPROVE_PROD" in
    true)
      echo "✅ Prod actions pre-approved via --approve_prod true"
      PROD_APPROVED="true"
      ;;
    false)
      echo "ℹ️  Prod actions skipped via --approve_prod false"
      ;;
    *)
      if [ -t 0 ]; then
        PROMPT="⚠️  Type 'yes' to touch PRODUCTION function '$FUNCTION_NAME' (region: $AWS_REGION) —"
        [ "$PROD_NEEDS_DEPLOY" = "true" ] && PROMPT="$PROMPT code deploy"
        [ "$PROD_NEEDS_DEPLOY" = "true" ] && [ "$PROD_NEEDS_ENV_SYNC" = "true" ] && PROMPT="$PROMPT +"
        [ "$PROD_NEEDS_ENV_SYNC" = "true" ] && PROMPT="$PROMPT env sync"
        read -r -p "$PROMPT: " CONFIRM
        if [ "$CONFIRM" = "yes" ]; then
          PROD_APPROVED="true"
        else
          echo "ℹ️  Prod actions not confirmed — skipping"
        fi
      else
        echo "ℹ️  No TTY to prompt for prod approval — skipping (pass --approve_prod true|false in non-interactive contexts)"
      fi
      ;;
  esac
fi

if [ "$PROD_NEEDS_DEPLOY" = "true" ]; then
  if [ "$PROD_APPROVED" = "true" ]; then
    deploy_to_function "$FUNCTION_NAME"
    DEPLOYED_PROD="true"
  else
    echo "ℹ️  Prod deploy skipped"
  fi
elif [ "$STAGE" = "prod" ] || [ "$STAGE" = "both" ]; then
  echo "ℹ️  Skipping prod deploy (pass --deploy true or omit to deploy)"
fi

# -------------------------
# Sync env vars → Lambda, once per stage actually selected in this run.
# Independent of --build — lets you sync env vars alone via --build false.
# Test is never gated (disposable target); prod reuses PROD_APPROVED above.
# -------------------------
if [ "$ENV_ACTION" != "skip" ]; then
  if [ "$STAGE" = "test" ] || [ "$STAGE" = "both" ]; then
    if [ -f .env.test ]; then
      sync_env_for_function "$TEST_FUNCTION_NAME" ".env.test"
    else
      echo "⚠️  .env.test not found — falling back to .env for $TEST_FUNCTION_NAME (won't carry a test-specific TABLE_PREFIX)"
      sync_env_for_function "$TEST_FUNCTION_NAME" ".env"
    fi
  fi
  if [ "$PROD_NEEDS_ENV_SYNC" = "true" ]; then
    if [ "$PROD_APPROVED" = "true" ]; then
      sync_env_for_function "$FUNCTION_NAME" ".env"
    else
      echo "ℹ️  Prod env sync skipped (not approved)"
    fi
  fi
else
  echo "ℹ️  Skipping env sync (pass --env_action push|add-missing|diff to enable)"
fi

echo "✅ Done — test deployed: $DEPLOYED_TEST | prod deployed: $DEPLOYED_PROD"
