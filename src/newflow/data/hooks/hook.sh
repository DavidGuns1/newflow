#!/bin/sh
# Hook of NEWFLOW: no unchecked code on the main branch, no keys in a push. `newflow uninstall` takes it out.
# The hook that was here before lies beside it and runs first, with the same arguments and input.
[ "${newflow_in-}" = $$ ] && exit 0  # the one from before is this file as well: two installers at the same moment
newflow_in=$$
before=$0.before-newflow
if [ -x "$before" ]; then
  input=$(cat; echo .)
  input=${input%.}  # the dot has saved the line ends
  IFS= read -r first < "$before"
  case $first in
    '#!/bin/sh' | '#!/usr/bin/env sh') printf %s "$input" | (. "$before") ;;  # with our $0, by which husky finds its files
    *) printf %s "$input" | "$before" "$@" ;;
  esac || exit
  exec << EOF
$input
EOF
fi

kit=@PYTHON@
lines=
case ${0##*/}:${1-} in
  reference-transaction:prepared)
    while read -r old new ref; do
      case $ref in refs/heads/@PATTERN@ | refs/remotes/*/@PATTERN@) lines="$lines$old $new $ref
" ;; esac
    done
    case $lines in *' refs/heads/'*) ;; *) exit 0 ;; esac ;;  # another branch: no program is started
  pre-push:*) lines=$(cat) ;;
  *) exit 0 ;;
esac

set -- verify --hook "${0##*/}" --main '@MAIN@' -- "$@"
if [ -x "$kit" ]; then
  set -- "$kit" -E -P -m newflow "$@"
elif command -v newflow > /dev/null 2>&1; then
  set -- newflow "$@"
elif [ -e .newflow/config.toml ]; then
  echo "newflow: $kit is gone, and nobody else can tell whether this code was checked" >&2
  echo "hint: uv tool install --python 3.13 git+https://github.com/DavidGuns1/newflow, then newflow install" >&2
  exit 1
else
  exit 0  # the kit has left this project
fi
exec "$@" << EOF
$lines
EOF
