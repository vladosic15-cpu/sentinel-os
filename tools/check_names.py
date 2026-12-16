"""Поиск имён, которые используются, но нигде не объявлены.

Стандартная библиотека, без внешних зависимостей. Ловит именно тот класс
ошибок, который не виден ни компилятору, ни обычным проверкам: имя прочитано,
но не импортировано и не определено — падает только в момент выполнения, уже
у пользователя. Дважды это стоило выпуска: сначала так сорвался опрос
температур на ветке «источник не найден», потом из main() пропала строка
разбора аргументов, приложение перестало показывать окно, а журнал при этом
выглядел здоровым — и это ушло в поставку.

Как считается: исходник разбирается на области видимости — модуль, функции,
лямбды, классы, включения. Имя известно, если оно связано в своей области,
в любой внешней для неё или является встроенным. Связыванием считается всё,
что даёт имя: присваивание, def, class, параметр, import, for, with, except,
включение, образец match.

Области видимости здесь не формальность, а суть проверки. Пока имена
собирались по всему файлу сразу, имя `args`, связанное в _parse_args,
считалось объявленным и в main(): пропажа строки разбора аргументов
прошла мимо. По той же причине проверка «мягкая»: имя, связанное в своей
или внешней области, вопроса не вызывает, поэтому ложных срабатываний
почти нет.
"""
import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET_DIRS = ("core", "ui", "plugins", "tools", "tests")
TARGET_FILES = ("main.pyw",)

# __class__ не встроенное имя, но доступно внутри методов: его кладёт
# туда сама функция super() без аргументов.
BUILTINS = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__spec__", "__loader__",
    "__builtins__", "__debug__", "__class__",
}

_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class _Scope:
    """Область видимости: что в ней связано и что в ней прочитано."""

    def __init__(self, parent=None):
        self.parent = parent
        self.children = []
        self.bound = set()
        self.used = []          # [(имя, строка)]
        if parent is not None:
            parent.children.append(self)

    def knows(self, name) -> bool:
        scope = self
        while scope is not None:
            if name in scope.bound or "*" in scope.bound:
                return True
            scope = scope.parent
        return name in BUILTINS

    def all(self):
        yield self
        for child in self.children:
            yield from child.all()


def _function_scope(node, scope, module):
    """Новая область для функции или лямбды.

    Параметры и тело относятся к новой области, а значения по умолчанию
    и аннотации — к наружной: их вычисляют до входа в функцию, и имена
    в них ищутся там же, где записано def.
    """
    inner = _Scope(scope)
    arguments = node.args
    for argument in [*arguments.posonlyargs, *arguments.args,
                     *arguments.kwonlyargs]:
        inner.bound.add(argument.arg)
        if argument.annotation is not None:
            _bind(argument.annotation, scope, module)
    for optional in (arguments.vararg, arguments.kwarg):
        if optional is not None:
            inner.bound.add(optional.arg)
            if optional.annotation is not None:
                _bind(optional.annotation, scope, module)
    for default in [*arguments.defaults,
                    *[d for d in arguments.kw_defaults if d is not None]]:
        _bind(default, scope, module)

    for item in (node.body if isinstance(node.body, list) else [node.body]):
        _bind(item, inner, module)
    return inner


def _bind(node, scope, module):
    """Разбирает узел: связывает имена и замечает прочитанные.

    Решение принимается по самому узлу, а не по его детям: def, class
    и import связывают имя тем, что объявляют его сами, а не тем, что
    внутри них. Всё остальное разбирается по детям.
    """
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            scope.bound.add(node.id)
        else:
            scope.used.append((node.id, node.lineno))
        return

    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        scope.bound.add(node.name)
        for decoration in node.decorator_list:
            _bind(decoration, scope, module)
        if node.returns is not None:
            _bind(node.returns, scope, module)
        _function_scope(node, scope, module)
        return

    if isinstance(node, ast.Lambda):
        _function_scope(node, scope, module)
        return

    if isinstance(node, ast.ClassDef):
        scope.bound.add(node.name)
        for outer in [*node.decorator_list, *node.bases,
                      *[word.value for word in node.keywords]]:
            _bind(outer, scope, module)
        inner = _Scope(scope)
        for item in node.body:
            _bind(item, inner, module)
        return

    if isinstance(node, _COMPREHENSIONS):
        # Включение считает свои переменные в своей области: наружу они
        # не выходят, и снаружи их не видно. Область одна на всё включение,
        # иначе переменная не была бы видна в выражении при ней.
        inner = _Scope(scope)
        for item in ast.iter_child_nodes(node):
            _bind(item, inner, module)
        return

    if isinstance(node, (ast.Import, ast.ImportFrom)):
        for alias in node.names:
            if alias.name == "*":
                # Что принесёт звёздочка, разбор не знает: считаем, что
                # известны любые имена, — молчать честнее, чем обвинить
                # во всём файле.
                scope.bound.add("*")
            else:
                scope.bound.add((alias.asname or alias.name).split(".")[0])
        return

    if isinstance(node, ast.ExceptHandler) and node.name:
        scope.bound.add(node.name)
    elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
        scope.bound.add(node.name)
    elif isinstance(node, ast.MatchMapping) and node.rest:
        scope.bound.add(node.rest)
    elif isinstance(node, ast.Global):
        # Объявленное global живёт на уровне модуля, откуда видно всем.
        module.bound.update(node.names)
        return
    elif isinstance(node, ast.Nonlocal):
        (scope.parent or module).bound.update(node.names)
        return

    for child in ast.iter_child_nodes(node):
        _bind(child, scope, module)


def scan_source(src: str, filename: str = "<образец>"):
    """Проблемы в исходнике, переданном строкой.

    Отдельно от scan_file ради самопроверки: образец можно разобрать,
    не создавая файл.
    """
    try:
        tree = ast.parse(src, filename=filename)
    except SyntaxError as e:
        return [(e.lineno or 0, f"синтаксическая ошибка: {e.msg}")]

    module = _Scope()
    for item in tree.body:
        _bind(item, module, module)

    problems = []
    for scope in module.all():
        for name, line in scope.used:
            if scope.knows(name):
                continue
            problems.append(
                (line, f"имя {name!r} используется, но нигде не объявлено"))
    problems.sort(key=lambda problem: problem[0])
    return problems


def scan_file(path: Path):
    try:
        src = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    return scan_source(src, str(path))


def iter_files():
    for d in TARGET_DIRS:
        folder = ROOT / d
        if folder.is_dir():
            for p in sorted(folder.rglob("*.py")):
                if "__pycache__" in p.parts:
                    continue
                yield p
    for f in TARGET_FILES:
        p = ROOT / f
        if p.is_file():
            yield p


def main() -> int:
    total = 0
    checked = 0
    for path in iter_files():
        checked += 1
        for line, msg in scan_file(path):
            total += 1
            rel = path.relative_to(ROOT)
            print(f"  {rel}:{line}: {msg}")
    if total:
        print(f"Найдено проблем: {total} (проверено файлов: {checked})")
        return 1
    print(f"Необъявленных имён нет (проверено файлов: {checked})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
