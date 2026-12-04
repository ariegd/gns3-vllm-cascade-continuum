# gns3-vllm-cascade-continuum
Laboratorio de redes e inteligencia artificial diseñado para evaluar la **comunicación en cascada (model cascading) entre múltiples modelos LLM** desplegados sobre un continuo **Edge–Fog–Cloud** simulado en **GNS3**.

## Objetivo del Proyecto
El propósito principal de este repositorio es analizar el comportamiento, la latencia y el enrutamiento de peticiones cuando distintos modelos de lenguaje colaboran en cascada a través de una topología de red real virtualizada:

* **Inferencia en Cascada (Edge $\rightarrow$ Fog $\rightarrow$ Cloud):** Evaluación del flujo de consultas desde modelos ligeros en el borde (ej. `Phi-3.5-mini-instruct`) hacia modelos de mayor capacidad en capas superiores (ej. `Qwen2.5-Coder-7B-Instruct`) según la complejidad de la tarea o el estado de la red.
* **Replicación de Topologías (`Atlas` y `Compas`):** Implementación paso a paso en GNS3 de la arquitectura **Atlas** como escenario base y posterior despliegue y comparativa con la topología **Compas** para validar su funcionamiento bajo distintas condiciones de red.
* **Infraestructura Reproducible y Sin Duplicación de Datos:** Uso de contenedores Docker minimalistas (`rocm/vllm-net`) con herramientas de diagnóstico de red y compartición directa de la caché local de Hugging Face del host mediante montajes enlazados (`bind mounts`).
