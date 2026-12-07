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
