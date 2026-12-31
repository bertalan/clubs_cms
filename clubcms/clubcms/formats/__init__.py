"""
How each language writes a date, where Django has nothing or is wrong.

Every language needs WEEKDAY_DATE_FORMAT, which Django does not know: in a language
without it the date would come out as random letters.

A month is never a number: who reads 04/03/2026 does not know if it is April or March. The
short dates follow the pattern yMMMd of the CLDR, the conventions that the browsers and the
phones use, with its short names of the months. Where Django has another name, the right
one is in the small catalogue of the language in ``locale/``, and so are the names of the
Italian days and months, lowercase.
"""
