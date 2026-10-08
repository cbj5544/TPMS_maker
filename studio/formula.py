"""Restricted mathematical expressions for user-defined implicit surfaces.

Expressions are interpreted as an AST, never executed as Python code.
Coordinates are radians: one cell spans 2*pi along each axis.
"""
import ast
from functools import lru_cache
import math
import operator
import numpy as np

DEFAULT_EXPRESSION = "sin(x)*cos(y) + sin(y)*cos(z) + sin(z)*cos(x)"
FUNCTIONS = {name: getattr(np, name) for name in ("sin", "cos", "tan", "sqrt", "exp", "log", "abs")}
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: np.divide, ast.Pow: np.power}


class FormulaError(ValueError):
    pass


@lru_cache(maxsize=64)
def parse_expression(expression):
    if not isinstance(expression, str) or not expression.strip():
        raise FormulaError("Enter an expression for F(x, y, z).")
    if len(expression) > 1024:
        raise FormulaError("The expression is too long (maximum 1,024 characters).")
    source = " ".join(expression.split()).replace("^", "**")
    if "=" in source:
        pieces = source.split("=")
        if len(pieces) != 2 or pieces[1].strip() not in ("0", "0.0"):
            raise FormulaError("Enter an expression or an equation ending in '= 0'.")
        source = pieces[0].strip()
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, RecursionError) as error:
        raise FormulaError("Invalid syntax. Check parentheses, operators and function names.") from error
    if sum(1 for _ in ast.walk(tree)) > 192:
        raise FormulaError("The expression is too complex. Use fewer operations.")

    def check(node, depth=0):
        if depth > 24:
            raise FormulaError("The expression is nested too deeply.")
        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, float) or abs(node.value) > 1e6 or not math.isfinite(node.value):
                raise FormulaError("Use finite numeric constants with magnitude at most 1,000,000.")
        elif isinstance(node, ast.Name):
            if node.id not in ("x", "y", "z", "pi", "e"):
                raise FormulaError(f"Unknown variable '{node.id}'. Use x, y, z, pi or e.")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            check(node.operand, depth + 1)
        elif isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            check(node.left, depth + 1)
            check(node.right, depth + 1)
            if isinstance(node.op, ast.Pow):
                power = node.right
                if isinstance(power, ast.UnaryOp) and isinstance(power.op, (ast.USub, ast.UAdd)):
                    power = power.operand
                if not isinstance(power, ast.Constant) or abs(power.value) > 16:
                    raise FormulaError("Powers must use a numeric constant from -16 to 16.")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS:
            if len(node.args) != 1 or node.keywords:
                raise FormulaError(f"{node.func.id} requires exactly one argument.")
            check(node.args[0], depth + 1)
        else:
            raise FormulaError("Unsupported expression. Use arithmetic and sin, cos, tan, sqrt, abs, exp or log; use sin(x), not np.sin(x).")

    check(tree.body)
    return tree.body


def evaluate(expression, x, y, z):
    tree = parse_expression(expression)
    variables = {"x": x, "y": y, "z": z, "pi": np.pi, "e": np.e}

    def visit(node):
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return variables[node.id]
        if isinstance(node, ast.UnaryOp):
            return -visit(node.operand) if isinstance(node.op, ast.USub) else visit(node.operand)
        if isinstance(node, ast.BinOp):
            return OPERATORS[type(node.op)](visit(node.left), visit(node.right))
        return FUNCTIONS[node.func.id](visit(node.args[0]))

    try:
        with np.errstate(all="raise"):
            values = np.broadcast_to(np.asarray(visit(tree), dtype=np.float64), np.broadcast_shapes(np.shape(x), np.shape(y), np.shape(z)))
            if not np.isfinite(values).all() or np.max(np.abs(values)) > 1e12:
                raise FormulaError("The expression produces non-finite or excessively large values. Check divisions, roots, logarithms and exponents.")
            return values.astype(np.float32)
    except (FloatingPointError, OverflowError, ZeroDivisionError) as error:
        raise FormulaError("The expression is undefined on the sampling grid. Check division by zero, sqrt/log domains and overflow.") from error


def check_field(values):
    low, high = float(np.min(values)), float(np.max(values))
    if low == high:
        raise FormulaError("The expression is constant on the sampling grid; it cannot define a surface.")
    if not low < 0 < high:
        raise FormulaError("No zero crossing was found in the sampled domain. F(x,y,z) must have both positive and negative values. Adjust the expression or domain.")


def validate_surface(expression, counts=(1, 1, 1)):
    """Small preflight grid. Full-grid and mesh checks still run in the worker."""
    axes = [np.linspace(-np.pi*n, np.pi*n, 25) for n in counts]
    grid = np.meshgrid(*axes, indexing="ij", sparse=True)
    check_field(evaluate(expression, *grid))
    warnings = []
    # A boundary sample can find a seam, but cannot prove global periodicity.
    face = np.linspace(-np.pi, np.pi, 13)
    a, b = np.meshgrid(face, face, indexing="ij")
    for axis in range(3):
        lower = [a, b]
        upper = [a, b]
        lower.insert(axis, -np.pi)
        upper.insert(axis, np.pi)
        if not np.allclose(evaluate(expression, *lower), evaluate(expression, *upper), rtol=1e-4, atol=1e-5):
            warnings.append("The formula may not repeat continuously every cell. Opposite unit-cell faces differ.")
            break
    return warnings


def engine_function(expression):
    parse_expression(expression)

    def field(x, y, z, k=2*np.pi):
        values = evaluate(expression, k*x, k*y, k*z)
        check_field(values)
        return values

    return field
