# AGENTS.md

Guía para agentes (y personas) que trabajan en este repo.

## Proyecto

Este archivo cubre solo lo específico de agentes y el formato de tickets. Para el resto, la fuente de verdad es:

- [`README.md`](README.md): arquitectura y [reparto de roles](README.md#-role-split-task-assignment) (los números de rol 1–7 que usan los labels de abajo).
- [`CONTRIBUTING.md`](CONTRIBUTING.md): flujo de Git, nombres de ramas, formato de commits y PRs.
- `docs/`: contexto y decisiones.

## Tickets (GitHub Issues)

### Formato

Cada ticket se escribe como historia de usuario, con estas secciones:

- **Historia:** "Como [quién], quiero [qué], para [para qué]".
- **Criterios de aceptación:** lista verificable de lo que tiene que cumplirse.
- **Resultado esperado:** qué queda funcionando al cerrarlo.
- **Tests y docs:** los tests unitarios y la documentación van dentro de cada ticket, no en tickets aparte. Un ticket no está terminado sin ellos.
- **Labels**, **estimación** (S = hasta 1 día, M = 2 a 3 días) y **depende de**.

### Labels de rol y dependencias

- Todo ticket lleva el label del rol dueño: `rol-N-nombre`, por ejemplo `rol-6-api`.
- Si un ticket depende del trabajo de otro rol, lleva además un label por cada rol del que depende: `depende-rol-N-nombre`, por ejemplo `depende-rol-5-rag`.
- Nombres de label por rol: `rol-1-lead`, `rol-2-extraccion`, `rol-3-chunking`, `rol-4-indexado`, `rol-5-rag`, `rol-6-api`, `rol-7-ui` (con el prefijo `depende-` para dependencias).
- Las dependencias entre tickets del mismo rol no llevan label: se indican en "Depende de" (y como link entre issues en GitHub).

## Cómo escribir (README, commits, textos de la UI)

Escribimos como le explicaríamos algo a una persona del equipo que no estuvo en la conversación.

**Tono.** Directo y concreto. Primero qué hace o qué cambió; después el porqué, si hace falta. Se nombra lo que se puede ver o medir (archivo, comando, número) en lugar de calificarlo.

**Oraciones.** Una idea por oración, alrededor de 20 palabras y nunca más de 30. Párrafos de hasta 4 oraciones. Listas solo para cosas que son una lista.

| Dónde | Forma |
|---|---|
| README | Qué es (1 oración), cómo correrlo (comandos copiables), cómo configurarlo. |
| Commit | `tipo: verbo en imperativo` en inglés, hasta 72 caracteres. El cuerpo explica el porqué. |
| Botones | Verbo + objeto, igual en todo el recorrido: "Guardar cambios" confirma con "Cambios guardados". |
| Errores en la UI | Qué pasó y cómo resolverlo. Sin disculpas ni códigos internos. |
| Pantallas vacías | La primera acción que puede hacer la persona. |

El idioma de la UI y del README es el que ya usa el proyecto.

**Palabras a evitar** y qué poner en su lugar:

| En vez de | Escribir |
|---|---|
| robusto, potente, de primer nivel / robust, powerful | qué soporta o qué falla no permite |
| seamless, sin fricciones | los pasos que ya no hacen falta |
| simplemente, fácilmente / simply, just | nada: se borra |
| optimizar, mejorar (sin dato) | qué cambió y cuánto |
| leverage, utilizar | usar |
| etc., entre otros | la lista completa o un ejemplo |

## Reglas para agentes

- No asumas lo que no está en el código: verificalo leyendo el archivo o ejecutando el comando, y si no se puede, decilo.
- Tocá solo los archivos que el pedido necesita. Si ves otro problema, avisá y no lo arregles.
- Entre dos soluciones, elegí el cambio más chico que resuelve el problema.
- Antes de una feature nueva, hacé preguntas hasta tener clara la spec: para quién es, qué entra, qué queda afuera y cómo se comprueba que funciona. Recién después escribí código.
- El trabajo pendiente se registra como issue de GitHub (`gh issue create`), con contexto y criterio de cierre. No alcanza con dejarlo en el chat o en la memoria de la sesión.
