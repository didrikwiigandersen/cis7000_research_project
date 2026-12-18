#!/bin/bash
exec bash "$(dirname "$0")/../_l4_common/check_l4.sh" "$1" "$(cd "$(dirname "$0")" && pwd)/ref"
