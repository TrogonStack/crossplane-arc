#!/usr/bin/env bash

release_python() {
  uv run --no-project --with pyyaml==6.0.3 --python 3.13 python -B "$@"
}
