# Renders TikZ pictures of imported exams. Runs without any HNCode data or secret.
FROM debian:12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 poppler-utils texlive-latex-base texlive-latex-recommended \
        texlive-pictures texlive-latex-extra texlive-fonts-recommended \
        texlive-lang-other preview-latex-style lmodern \
    && rm -rf /var/lib/apt/lists/* /usr/share/doc /usr/share/man
RUN useradd --uid 10001 --no-create-home render \
    && printf 'shell_escape = f\nopenin_any = p\nopenout_any = p\n' >> /etc/texmf/texmf.d/99quiz.cnf \
    && update-texmf && mktexlsr >/dev/null 2>&1
COPY server.py /srv/server.py
USER render
ENV HOME=/tmp TEXMFVAR=/tmp/texmf PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
CMD ["python3", "-I", "/srv/server.py"]
