"""Small compileable examples for deterministic LaTeX import."""

import io
from zipfile import ZIP_DEFLATED, ZipFile

LATEX_QUESTIONS = r"""
\section{Toan}
\question[2] Calculate $\frac{1}{2}+\frac{1}{2}$.
\begin{choices}
\choice $0$
\CorrectChoice $1$
\choice $2$
\end{choices}
\begin{solution}The two halves make one whole.\end{solution}

\question[3] Select the even numbers.
\begin{checkboxes}
\CorrectChoice $2$
\choice $3$
\CorrectChoice $4$
\end{checkboxes}

\section{English}
\quizpassage{Lan goes to school by bus. She enjoys reading.}
\question[2] How does Lan go to school?
\begin{choices}
\choice By bike
\CorrectChoice By bus
\end{choices}
\question[3] What does Lan enjoy?
\shortans{reading}
\quizendpassage
"""
PREAMBLE = r"""\documentclass{exam}
\usepackage[utf8]{inputenc}
\usepackage{amsmath}
\newcommand{\shortans}[1]{\par Answer: #1}
\newcommand{\quizpassage}[1]{\par\medskip #1\par}
\newcommand{\quizendpassage}{\par\medskip}
\begin{document}
\begin{questions}
"""
POSTAMBLE = r"\end{questions}" + "\n" + r"\end{document}"
LATEX_MAIN = PREAMBLE + LATEX_QUESTIONS + POSTAMBLE


def latex_project():
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("main.tex", PREAMBLE + r"\input{questions}" + "\n" + POSTAMBLE)
        archive.writestr("questions.tex", LATEX_QUESTIONS)
    return output.getvalue()
