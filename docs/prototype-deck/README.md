# Prototype deck (HTML editable)

Versión **editable** de la presentación del prototipo (la misma de
`docs/prototype-presentation.pdf`), en un único archivo HTML autocontenido:
[`index.html`](./index.html). Son 19 slides en formato 16:9; el CSS está arriba,
dentro de `<style>`, y cada slide es un `<section class="slide">`.

## Cómo verla

1. `git pull` (o cambiate a la rama del PR).
2. Abre `docs/prototype-deck/index.html` en el navegador (doble clic).
   - Necesita internet la primera vez: las tipografías se cargan de Google Fonts.

## Cómo proponer cambios (por Git)

La política del repo es **una rama por cambio** y **solo ingrevelo mergea a
`main`**. Para que cada quien revise y sugiera ajustes:

**Opción A — comentarios (lo más simple).** Deja tus observaciones en el PR del
deck (puedes usar "Suggested change" de GitHub para proponer el texto exacto).

**Opción B — tu propia rama (para cambios concretos):**

```bash
git checkout main && git pull
git checkout -b revision/<tu-nombre>-deck      # p. ej. revision/dario-deck
# edita docs/prototype-deck/index.html
git add docs/prototype-deck/index.html
git commit -m "docs(deck): <qué ajustaste>"
git push -u origin revision/<tu-nombre>-deck
```

Luego abre un PR hacia `main`. ingrevelo consolida los aportes de todos y mergea.

## Al editar

- Mantén el formato 16:9: si un slide crece de más, baja tamaños de fuente o
  espaciados en vez de dejar que se desborde.
- Los textos de ejemplo y del apéndice salen de los bancos de preguntas del
  equipo (`tests/eval/`); si cambias una cifra, verifícala contra el PDF fuente.

## Notas del presentador · Diapositiva 12

“How did Apple’s net sales change from 2021 to 2022?” Use this example to explain how an analyst can verify the figures on the cited page. Then introduce the proposed next step of comparing the same metric across companies.

| Team member | Area |
| --- | --- |
| Manuel | Integration and DevOps |
| Juan Pablo | Cleaning and chunking |
| Albano | Indexing and vector DB |
| Franccesco and Cesar | RAG pipeline and prompts |
| Leo | API (FastAPI) |
| Dario | Interface and demo |
| Everyone | Extraction, EDA, evaluation |
