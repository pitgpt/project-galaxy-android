package com.pitgpt.galaxy.data.providers.comfyui

import com.pitgpt.galaxy.core.model.ImageGenerationRequest
import org.json.JSONObject

data class ComfyUiNodeInput(val nodeId: String, val inputName: String) {
    init {
        require(nodeId.matches(Regex("[0-9]{1,12}"))) { "ComfyUI node ID is invalid" }
        require(inputName.matches(Regex("[A-Za-z0-9_]{1,64}"))) { "ComfyUI input name is invalid" }
    }
}

/**
 * A versioned, explicitly mapped ComfyUI API-format workflow.
 * No node IDs or input names are guessed by the adapter.
 */
data class ComfyUiWorkflowTemplate(
    val id: String,
    val workflowJson: String,
    val positivePrompt: ComfyUiNodeInput,
    val negativePrompt: ComfyUiNodeInput? = null,
    val width: ComfyUiNodeInput? = null,
    val height: ComfyUiNodeInput? = null,
    val seed: ComfyUiNodeInput? = null
) {
    init {
        require(id.matches(Regex("[A-Za-z0-9_.-]{1,96}"))) { "Workflow ID is invalid" }
        require(workflowJson.isNotBlank() && workflowJson.length <= MAX_WORKFLOW_JSON_CHARS) {
            "Workflow JSON is empty or too large"
        }
        require(runCatching { JSONObject(workflowJson) }.isSuccess) {
            "Workflow JSON must be a valid object"
        }
    }

    /** Validates every explicitly mapped node and input before a template is persisted. */
    fun validateMappings() {
        validateMappings(JSONObject(workflowJson))
    }

    fun buildPrompt(request: ImageGenerationRequest): JSONObject {
        require(request.workflowId == null || request.workflowId == id) {
            "The request references a different workflow"
        }
        val graph = JSONObject(workflowJson)
        validateMappings(graph)
        setInput(graph, positivePrompt, request.prompt)
        negativePrompt?.let { setInput(graph, it, request.negativePrompt.orEmpty()) }
        width?.let { setInput(graph, it, request.width) }
        height?.let { setInput(graph, it, request.height) }
        if (request.seed != null && seed != null) setInput(graph, seed, request.seed)
        return graph
    }

    private fun validateMappings(graph: JSONObject) {
        listOfNotNull(positivePrompt, negativePrompt, width, height, seed)
            .forEach { mappedInputs(graph, it) }
    }

    private fun setInput(graph: JSONObject, target: ComfyUiNodeInput, value: Any) {
        mappedInputs(graph, target).put(target.inputName, value)
    }

    private fun mappedInputs(graph: JSONObject, target: ComfyUiNodeInput): JSONObject {
        val node = graph.optJSONObject(target.nodeId)
            ?: throw IllegalArgumentException("Workflow is missing a mapped node")
        val inputs = node.optJSONObject("inputs")
            ?: throw IllegalArgumentException("Workflow mapped node has no inputs object")
        require(inputs.has(target.inputName)) { "Workflow is missing a mapped input" }
        return inputs
    }

    /** Avoid exposing user-controlled workflow IDs or imported graph metadata in logs. */
    override fun toString(): String =
        "ComfyUiWorkflowTemplate(configured=${id.isNotBlank()}, workflowJsonChars=${workflowJson.length}, " +
            "positivePromptConfigured=true, negativePromptConfigured=${negativePrompt != null}, " +
            "widthConfigured=${width != null}, heightConfigured=${height != null}, " +
            "seedConfigured=${seed != null})"

    companion object {
        const val MAX_WORKFLOW_JSON_CHARS = 2 * 1024 * 1024
    }
}
