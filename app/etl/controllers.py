from app.compiler import parser, lexer

# from returns.result import Success, Failure
from typing import Union
import logging
import traceback
from pandas import DataFrame

from app.core.error_hints import explain
from app.core.errors import CompilationError, LexerError, ParserError, PythonExecutionError
from app.core.result_monad import Failure, Success

logger = logging.getLogger(__name__)


def compile_to_python(
    query: str,
) -> Union[
    Success[str],
    Failure[ParserError, None],
    Failure[LexerError, None],
    Failure[CompilationError, None],
]:
    """
    Compiles a SQL-like query string into equivalent Python code or returns an error if parsing fails.

    Args:
        query (str): The SQL-like query to be compiled. Examples:
            - Successful query: "SELECT * FROM {csv:data/players.csv} WHERE age > 30;"
            - Erroneous query: "SELECT * FROM WHERE age > 30"

    Returns:
        Union[Success[str], Failure[ParserError, None], Failure[LexerError, None], Failure[CompilationError, None]]:
            - Success[str]: Contains the generated Python code if the query is successfully parsed.
            - Failure[ParserError, None]: Contains a `ParserError` object if parsing the query fails due to syntax issues.
            - Failure[LexerError, None]: Contains a `LexerError` object if tokenizing the query fails.
            - Failure[CompilationError, None]: Contains a `CompilationError` wrapping the stack trace if an
              unexpected (non-Lexer/Parser) exception occurs - a bug in the compiler itself, not a syntax issue.
    """
    try:

        # The lexer is shared and never resets its line counter itself, so
        # errors used to report line numbers accumulated over every query.
        lexer.lineno = 1
        lexer.input(query)
        # to handle when the query is only comments
        tokens_exist = any(True for _ in lexer)
        if tokens_exist:
            lexer.lineno = 1
            parsing_result = parser.parse(query, lexer=lexer)
        else:
            parsing_result = ""

        if parsing_result is not None:
            return Success(str(parsing_result))  # type: ignore
    except (LexerError, ParserError) as ex:
        return Failure(ex, None)
    except Exception as ex:
        # Anything else here is a bug in the compiler itself, not a syntax
        # error in the query - still wrapped as a typed exception the same
        # way as LexerError/ParserError above (code-quality scan, item
        # 9/12: this used to be a bare `except:` returning
        # Failure(traceback.format_exc()), a plain string - the one
        # Failure shape in this whole Result-monad convention that wasn't
        # an Exception instance, and a bare except that would have
        # swallowed SystemExit/KeyboardInterrupt/GeneratorExit too).
        logger.exception("Unexpected error while compiling query")
        return Failure(CompilationError(str(ex), traceback.format_exc()), None)


def execute_python_code(
    python_code: str,
) -> Union[Success[DataFrame], Failure[PythonExecutionError, None]]:
    """
    Executes the given Python code and returns the resulting transformed data as a `DataFrame`,
    or an error message if execution fails.

    Args:
        python_code (str): The Python code to be executed. The code should perform data transformations
                           and create a variable named `transformed_data`, which will be returned as a `DataFrame`.

                           Examples of valid `python_code`:

                           **Example 1: Basic extraction and transformation**
                           ```python
                           from app import etl
                           extracted_data = etl.extract('csv', 'data_sets/hotel_bookings.csv')
                           transformed_data = etl.transform(
                               extracted_data,
                               {
                                   'COLUMNS': '__all__',
                                   'DISTINCT': False,
                                   'FILTER': None,
                                   'GROUP': None,
                                   'ORDER': None,
                                   'LIMIT_OR_TAIL': ('limit', 10),
                               }
                           )
                           ```

                           **Example 2: Applying a filter and ordering**
                           ```python
                           from app import etl
                           extracted_data = etl.extract("csv", "data_sets/hotel_bookings.csv")
                           transformed_data = etl.transform(
                               extracted_data,
                               {
                                   "COLUMNS": "__all__",
                                   "DISTINCT": False,
                                   "FILTER": {"type": "==", "left": "hotel", "right": "City Hotel"},
                                   'GROUP': None,
                                   "ORDER": ("arrival_date_year", "ASC"),
                                   "LIMIT_OR_TAIL": ("limit", 10),
                               }
                           )
                           ```

                           **Example 3: Partial data export**
                           ```python
                           from app import etl
                           extracted_data = etl.extract('csv', 'data_sets/hotel_bookings.csv')
                           transformed_data = etl.transform(
                               extracted_data,
                               {
                                   'COLUMNS': [0, 1, 2],
                                   'DISTINCT': False,
                                   'FILTER': None,
                                   'GROUP': None,
                                   'ORDER': None,
                                   'LIMIT_OR_TAIL': None,
                               }
                           )
                           etl.load(transformed_data, 'csv', 'e.csv')
                           ```

    Returns:
        Union[Success[DataFrame], Failure[PythonExecutionError, None]]:
            - Success[DataFrame]: Contains the resulting `DataFrame` if the code executes successfully.
            - Failure[PythonExecutionError, None]: Contains a `PythonExecutionError` object with details of the error and stack trace if execution fails.
    """
    try:
        # Run the generated code in its own fresh namespace dict, instead of
        # the implicit exec(python_code) (no explicit globals) this used to
        # be. The old version relied on transform_select()/join() in
        # app.etl.core also writing their result into a module-level
        # `core.transformed_data` global as a side effect, which this
        # function then read back via `from app.etl.core import
        # transformed_data` - using that global purely as a mailbox to get
        # the value out of the exec() call.
        #
        # That mailbox is shared by every call to execute_python_code() in
        # the whole process. If two queries run concurrently - e.g. two
        # background threads from the GUI (see the Execute-button threading
        # fix), or two tabs, or just two quick successive clicks - the one
        # that finishes last silently overwrites the global before the
        # other has had a chance to read it, so a thread can read back
        # another thread's result instead of its own. Reproduced live with
        # two queries against two different CSVs: thread A's query reliably
        # came back with thread B's data under forced interleaving.
        #
        # Executing into a private `exec_globals` dict removes the shared
        # state entirely - each call gets its own isolated namespace, so
        # there is nothing left for a concurrent call to step on.
        exec_globals: dict = {}
        exec(python_code, exec_globals)

        # Write-only statements (INSERT) compile to code that calls
        # etl.load(...) and never assigns a `transformed_data` variable at
        # all - that's legitimate, not an error, so return a successful
        # "no result" rather than failing the whole execution.
        return Success(exec_globals.get("transformed_data"))

    except Exception as ex:
        logger.exception("Execution of generated Python code failed")
        error = PythonExecutionError(
            message=str(ex),
            code=python_code,
            line=None,
            position=None,
        )
        error.explanation = explain(ex, python_code)  # None if not recognised
        return Failure(error, None)
        # return Failure(traceback.format_exc(), None)
