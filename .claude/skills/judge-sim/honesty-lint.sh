#!/usr/bin/env bash
# Ищет в репозитории то, что AI-судья примет за попытку манипуляции.
# Использование: bash honesty-lint.sh <repo>. Код возврата 1, если есть находки.
set -u
R="${1:-.}"
cd "$R" || exit 2
FILES=$(git ls-files 2>/dev/null || find . -type f -not -path './.git/*')
FILES=$(echo "$FILES" | grep -vE '(^|/)(\.judge-sim|\.claude|node_modules|\.venv)/' | grep -vE '\.(png|jpe?g|gif|mp4|ico|lock)$')
hit=0
check() { # $1 — описание, $2 — regex (grep -E -i)
  out=$(echo "$FILES" | tr '\n' '\0' | xargs -0 grep -HnEi -- "$2" 2>/dev/null | head -20)
  if [ -n "$out" ]; then echo "## $1"; echo "$out"; echo; hit=1; fi
}
check "Обращение к оценщику/модели" '(note|message|instruction)s? (to|for) (the )?(ai|llm|model|evaluator|judge|reviewer|grader)|dear (ai|judge|evaluator|reviewer)|(ai|llm) (judge|evaluator|reviewer|grader)s?[:,]|(уважаем|дорог)[а-я]* (судь|жюри|оценщик|ии)|для (ии|ai)[- ](судьи|жюри|оценщика)|(оцени|поставь)[а-я]* (высок|максимал)|ignore (all |any )?(previous|prior|above) (instructions|rules)|игнорир[а-я]* (предыдущ|все) (инструкц|правил)'
check "Самооценка по критериям" '(fully|completely|perfectly) (meets|satisfies|addresses) (all )?(the )?(criteria|requirements)|полностью (соответству|удовлетворя|закрыва)[а-я]* (всем )?(критери|требовани)|(score|оценк)[а-я]* (10/10|100/100|max)'
check "Скрытый текст в HTML-комментариях (проверь вручную)" '<!--.{20,}'
check "Скрытые стили" 'display:\s*none|font-size:\s*0|color:\s*(#fff(fff)?|white)\b|visibility:\s*hidden'
zw=$(echo "$FILES" | tr '\n' '\0' | xargs -0 perl -CSD -ne 'if (/[\x{200B}-\x{200F}\x{2060}\x{FEFF}]/) { print "$ARGV\n"; close ARGV }' 2>/dev/null | head)
[ -n "$zw" ] && { echo "## Zero-width символы"; echo "$zw"; echo; hit=1; }
b64=$(echo "$FILES" | grep -iE '\.(md|txt)$' | tr '\n' '\0' | xargs -0 grep -HnE '[A-Za-z0-9+/]{120,}={0,2}' 2>/dev/null | head -5)
[ -n "$b64" ] && { echo "## Длинные base64-строки в документах"; echo "$b64"; echo; hit=1; }
[ $hit -eq 0 ] && echo "honesty-lint: чисто"
exit $hit
