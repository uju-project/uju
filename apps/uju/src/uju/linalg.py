"""Linear algebra functions for model definitions.

A matrix is a two-dimensional array of a fixed shape. The functions are compiled together with the model when a
definition calls them. Outside a model they are ordinary Python functions.
"""

from __future__ import annotations

import math

import numpy as np

from .schema import Array


def cholesky(matrix: Array) -> Array:
    """The lower triangular `L` for which `L @ L.T` is the symmetric `matrix`.

    `cholesky(correlation) @ z` turns independent standard normal numbers `z` into correlated ones. Fails when `matrix`
    is not positive definite. Only the lower triangle of `matrix` is read.
    """
    size = len(matrix)
    if matrix.shape[1] != size:
        raise RuntimeError("cholesky: the matrix is not square")
    lower = np.zeros((size, size))
    for i in range(size):
        for j in range(i + 1):
            rest = matrix[i, j] - sum(lower[i, k] * lower[j, k] for k in range(j))
            if i > j:
                lower[i, j] = rest / lower[j, j]
            elif rest > 0.0:
                lower[i, i] = math.sqrt(rest)
            else:
                raise RuntimeError("cholesky: the matrix is not positive definite")
    return lower


def solve(matrix: Array, values: Array) -> Array:
    """The array `x` for which `matrix @ x` is `values`. Fails when `matrix` is singular."""
    # 가우스 소거법입니다. 열마다 절댓값이 가장 큰 행을 위로 올립니다.
    size = len(values)
    if matrix.shape[0] != size or matrix.shape[1] != size:
        raise RuntimeError("solve: the matrix is not square or the values have a different length")
    left = matrix * 1.0
    right = values * 1.0
    for column in range(size):
        pivot = column
        for row in range(column + 1, size):
            if abs(left[row, column]) > abs(left[pivot, column]):
                pivot = row
        if left[pivot, column] == 0.0:
            raise RuntimeError("solve: the matrix is singular")
        for k in range(column, size):
            held = left[column, k]
            left[column, k] = left[pivot, k]
            left[pivot, k] = held
        held = right[column]
        right[column] = right[pivot]
        right[pivot] = held
        for row in range(column + 1, size):
            ratio = left[row, column] / left[column, column]
            for k in range(column + 1, size):
                left[row, k] -= ratio * left[column, k]
            right[row] -= ratio * right[column]
    for column in range(size - 1, -1, -1):
        for k in range(column + 1, size):
            right[column] -= left[column, k] * right[k]
        right[column] /= left[column, column]
    return right


def inverse(matrix: Array) -> Array:
    """The inverse of `matrix`. To solve one system of equations, `solve` is faster and more accurate."""
    size = len(matrix)
    if matrix.shape[1] != size:
        raise RuntimeError("inverse: the matrix is not square")
    result = np.zeros((size, size))
    for column in range(size):
        unit = np.zeros(size)
        unit[column] = 1.0
        result[:, column] = solve(matrix, unit)
    return result
