# Contributing

## Add or fix a language

Each file in `web/i18n` is one language. Copy `en.json` to your language's two-letter code, such as `pt.json`, set `_name` to the language's own name, and translate the values. Keep placeholders like `{name}` as they are. Corral lists the new language in its settings by itself.

## Run the tests

```
pip install psutil==7.2.2
python -m unittest discover -s tests -v
```

The tests that start and stop programs only run on Windows.

## Report a problem

Say which program was involved, what you expected and what happened. `%LOCALAPPDATA%\Corral\corral.log` often holds the reason. Check it for private paths before you share it.
