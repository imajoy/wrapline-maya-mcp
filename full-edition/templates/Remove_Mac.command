#!/bin/bash
exec bash "$(cd "$(dirname "$0")" && pwd)/app/setup.sh" --remove
