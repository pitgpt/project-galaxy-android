package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import java.util.UUID

/** Owner-bound, read-only view of the existing agent runtime. No task execution or grants. */
data class LilaTaskSummary(val id:String,val revision:Long,val identityRevision:Long,val state:String,
    val objective:String,val autonomy:String,val checkpointCount:Int,val planSteps:Int,
    val activeStep:String?,val errorCode:String?) {
    override fun toString()="LilaTaskSummary(revision=$revision,state=$state)"
}
data class LilaTaskDirectoryPage(val tasks:List<LilaTaskSummary>,val nextCursor:String?)
data class LilaTaskStep(val id:String,val expectedResult:String,val verification:String)
data class LilaTaskCheckpoint(val stepId:String,val kind:String,val exitCode:Int?,val sha256:String?,val gitCommit:String?)
data class LilaTaskDetail(val summary:LilaTaskSummary,val deliverables:List<String>,val acceptance:List<String>,
    val steps:List<LilaTaskStep>,val checkpoints:List<LilaTaskCheckpoint>) {
    override fun toString()="LilaTaskDetail(state=${summary.state},revision=${summary.revision})"
}
class LilaTaskDirectoryClient(private val api:LilaImageApiTransport) {
    private val states=setOf("created","planning","planned","awaiting_approval","queued","running","paused",
        "verifying","completed","failed","cancelled","interrupted","outcome_unknown")
    private fun invalid():Nothing=throw GalaxyApiException(null,"Core вернул некорректное состояние задачи.")
    private fun id(value:String):String{
        if(runCatching{UUID.fromString(value).toString()==value}.getOrDefault(false).not())invalid()
        return value
    }
    private fun str(j:JSONObject,k:String,max:Int):String {
        val v=j.opt(k) as? String ?: invalid()
        if(v.isBlank()||v.length>max||v.any{it=='\u0000'})invalid()
        return v
    }
    private fun optional(j:JSONObject,k:String,max:Int)=if(j.isNull(k)||!j.has(k))null else str(j,k,max)
    private fun long(j:JSONObject,k:String,min:Long):Long{
        val value=when(val v=j.opt(k)){is Int->v.toLong();is Long->v;else->invalid()}
        if(value<min)invalid()
        return value
    }
    private fun count(j:JSONObject,k:String)=long(j,k,0).also{if(it>16)invalid()}.toInt()
    private fun parse(j:JSONObject):LilaTaskSummary{
        val state=str(j,"state",40);val autonomy=str(j,"autonomy",2)
        if(state !in states||autonomy !in setOf("A0","A1","A2"))invalid()
        val plans=count(j,"plan_steps");val checkpoints=count(j,"checkpoint_count")
        if(checkpoints>plans)invalid()
        long(j,"recorded_at_ms",0)
        return LilaTaskSummary(id(str(j,"task_id",36)),long(j,"revision",1),long(j,"identity_revision",1),
            state,str(j,"objective",2048),autonomy,checkpoints,plans,optional(j,"active_step",80),optional(j,"error_code",40))
    }
    suspend fun list(cursor:String?=null):LilaTaskDirectoryPage {
        val path="/v1/lila/tasks/directory?limit=25"+(cursor?.let{"&cursor="+id(it)} ?: "")
        val json=api.requestJson("GET",path,maxResponseBytes=512*1024)
        val rows=json.optJSONArray("tasks") ?: invalid()
        if(rows.length()>25||!json.has("next_cursor"))invalid()
        val result=(0 until rows.length()).map{parse(rows.optJSONObject(it) ?: invalid())}
        val next=optional(json,"next_cursor",36)?.let{ id(it) }
        if(result.map{it.id}.toSet().size!=result.size || result.any{it.id==cursor}
            || (next!=null&&(next==cursor||next!=result.lastOrNull()?.id)))invalid()
        return LilaTaskDirectoryPage(result,next)
    }
    private fun strings(j:JSONObject,k:String):List<String>{
        val values=j.optJSONArray(k) ?: invalid()
        if(values.length() !in 1..8)invalid()
        return (0 until values.length()).map{idx->
            val v=values.opt(idx) as? String ?: invalid()
            if(v.isBlank()||v.length>2048)invalid()
            v
        }
    }
    suspend fun detail(taskId:String):LilaTaskDetail {
        val j=api.requestJson("GET","/v1/lila/tasks/"+id(taskId),maxResponseBytes=2*1024*1024)
        if(j.opt("task_id")!=taskId)invalid()
        val goal=j.optJSONObject("goal") ?: invalid()
        val plan=j.optJSONObject("plan")
        if(plan==null&&!j.isNull("plan"))invalid()
        val stepArray=plan?.let{it.optJSONArray("steps") ?: invalid()}
        val n=stepArray?.length() ?: 0
        if(n>16)invalid()
        val steps=(0 until n).map{
            val row=stepArray?.optJSONObject(it) ?: invalid()
            LilaTaskStep(str(row,"id",80),str(row,"expected_result",2048),str(row,"verification",80))
        }
        if(steps.map{it.id}.toSet().size!=steps.size)invalid()
        val cp=j.optJSONArray("checkpoints") ?: invalid()
        if(cp.length()>n)invalid()
        val checkpoints=(0 until cp.length()).map{
            val row=cp.optJSONObject(it) ?: invalid()
            val step=str(row,"step_id",80)
            if(steps.none{candidate->candidate.id==step})invalid()
            val obs=row.optJSONObject("observation") ?: invalid()
            val kind=str(obs,"kind",20)
            if(kind !in setOf("file","directory","process","git"))invalid()
            val exit=if(obs.isNull("exit_code"))null else obs.opt("exit_code") as? Int ?: invalid()
            val sha=optional(obs,"sha256",64)
            if(sha!=null&&!Regex("[a-f0-9]{64}").matches(sha))invalid()
            val commit=optional(obs,"project_git_commit",40)
            if(commit!=null&&!Regex("[a-f0-9]{40}").matches(commit))invalid()
            LilaTaskCheckpoint(step,kind,exit,sha,commit)
        }
        if(checkpoints.map{it.stepId}.toSet().size!=checkpoints.size)invalid()
        val mapped=JSONObject().put("task_id",taskId).put("revision",j.opt("revision"))
            .put("identity_revision",j.opt("identity_revision")).put("recorded_at_ms",j.opt("recorded_at_ms"))
            .put("state",j.opt("state")).put("objective",goal.opt("objective")).put("autonomy",goal.opt("autonomy"))
            .put("checkpoint_count",checkpoints.size).put("plan_steps",steps.size)
            .put("active_step",j.opt("active_step")).put("error_code",j.opt("error_code"))
        return LilaTaskDetail(parse(mapped),strings(goal,"deliverables"),strings(goal,"acceptance"),steps,checkpoints)
    }
}
