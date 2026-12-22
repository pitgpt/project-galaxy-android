package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import org.json.JSONArray
import java.util.UUID

internal data class LilaProjectReport(
    val id:String,
    val workspace:String,
    val requestedCommit:String,
    val observedCommit:String?,
    val assessment:String,
) {
    val assessmentLabel:String get()=when(assessment){
        "correct_revision" -> "Отчёт относится к запрошенному коммиту."
        "wrong_revision" -> "Выбран отчёт о другом коммите."
        "unverified_selection" -> "Выбранный отчёт не подтверждён."
        "eligible_not_chosen" -> "Подходящий отчёт не выбран."
        else -> "Подходящего отчёта нет."
    }
}

internal fun isCoreReportReviewId(value:String):Boolean =
    runCatching { UUID.fromString(value).toString()==value }.getOrDefault(false)

internal data class LilaTaskReportEvidence(
    val workspace:String,val taskId:String,val revision:Long,val stepId:String,val commit:String,
)

internal fun LilaTaskDetail.reportEvidence():LilaTaskReportEvidence? {
    val workspace=workspaceId ?: return null
    if(summary.state!="completed" || summary.checkpointCount!=summary.planSteps ||
        summary.checkpointCount!=checkpoints.size || summary.planSteps!=steps.size ||
        !Regex("[a-zA-Z0-9._-]{1,96}").matches(workspace)) return null
    val receipt=checkpoints.singleOrNull{cp->
        cp.kind=="process" && cp.exitCode==0 && cp.sha256!=null && cp.gitCommit!=null &&
            steps.any{it.id==cp.stepId && it.verification=="project_tests"}
    } ?: return null
    return LilaTaskReportEvidence(workspace,summary.id,summary.revision,receipt.stepId,checkNotNull(receipt.gitCommit))
}

internal class LilaProjectReportClient(private val api:LilaImageApiTransport) {
    suspend fun read(reviewId:String):LilaProjectReport {
        if(!isCoreReportReviewId(reviewId))
            throw GalaxyApiException(422,"Вставь полный ID из окна проверки проекта Desktop.")
        val json=api.requestJson("GET","/v1/lila/experiences/test-receipts/reviews/$reviewId",maxResponseBytes=65536)
        return parse(reviewId,json)
    }

    suspend fun record(evidence:LilaTaskReportEvidence,confirmed:Boolean):LilaProjectReport {
        val token=Regex("[a-zA-Z0-9._-]{1,96}")
        if(!confirmed || !isCoreReportReviewId(evidence.taskId) || evidence.revision<1 ||
            !token.matches(evidence.workspace) || !token.matches(evidence.stepId) ||
            !Regex("[0-9a-f]{40}").matches(evidence.commit))
            throw GalaxyApiException(422,"Сначала явно подтверди точную проверку завершённой задачи.")
        val selected=JSONObject().put("task_id",evidence.taskId).put("step_id",evidence.stepId)
        val body=JSONObject().put("workspace_id",evidence.workspace).put("task_ids",JSONArray().put(evidence.taskId))
            .put("requested_commit",evidence.commit).put("selected",selected)
        val reply=api.requestJson("POST","/v1/lila/experiences/test-receipts/reviews",body,maxResponseBytes=65536)
        val id=reply.opt("review_id") as? String
        if(id==null || !isCoreReportReviewId(id)) throw GalaxyApiException(null,"Core не подтвердил ID проверки.")
        val parsed=parse(id,reply)
        val launch=reply.getJSONObject("request")
        val target=launch.optJSONObject("selected")
        val tasks=launch.optJSONArray("task_ids")
        val sources=reply.optJSONArray("sources")
        val source=if(sources?.length()==1)sources.optJSONObject(0) else null
        val revision=when(val value=source?.opt("revision")){is Int->value.toLong();is Long->value;else->null}
        if(parsed.assessment!="correct_revision" || parsed.workspace!=evidence.workspace ||
            parsed.requestedCommit!=evidence.commit || parsed.observedCommit!=evidence.commit ||
            tasks?.length()!=1 || tasks.opt(0)!=evidence.taskId ||
            target?.opt("task_id")!=evidence.taskId || target?.opt("step_id")!=evidence.stepId ||
            source?.opt("task_id")!=evidence.taskId || revision!=evidence.revision)
            throw GalaxyApiException(409,"Core не подтвердил точную ревизию задачи. Ничего не прикреплено.")
        return parsed
    }

    private fun parse(expectedId:String,json:JSONObject):LilaProjectReport {
        fun invalid():Nothing=throw GalaxyApiException(null,"Core не подтвердил точную проверку проекта.")
        fun field(obj:JSONObject,key:String)=obj.opt(key) as? String ?: invalid()
        val commit=Regex("[0-9a-f]{40}")
        if(json.opt("protocol_version")!=1 || json.opt("review_id")!=expectedId) invalid()
        val request=json.optJSONObject("request") ?: invalid()
        val workspace=field(request,"workspace_id")
        val requested=field(request,"requested_commit")
        val observed=if(json.has("observed_commit") && json.isNull("observed_commit"))null
            else field(json,"observed_commit")
        val assessment=field(json,"assessment")
        if(!Regex("[a-zA-Z0-9._-]{1,96}").matches(workspace) || !commit.matches(requested) ||
            observed!=null&&!commit.matches(observed) ||
            assessment !in setOf("correct_revision","wrong_revision","unverified_selection","eligible_not_chosen","no_eligible") ||
            (assessment=="correct_revision" && observed!=requested) ||
            (assessment=="wrong_revision" && (observed==null || observed==requested))) invalid()
        return LilaProjectReport(expectedId,workspace,requested,observed,assessment)
    }
}
