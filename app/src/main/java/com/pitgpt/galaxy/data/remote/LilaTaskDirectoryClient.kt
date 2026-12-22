package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import org.json.JSONArray
import java.util.UUID

/** Owner-bound, read-only view of the existing agent runtime. No task execution or grants. */
data class LilaTaskSummary(val id:String,val revision:Long,val identityRevision:Long,val state:String,
    val objective:String,val autonomy:String,val checkpointCount:Int,val planSteps:Int,
    val activeStep:String?,val errorCode:String?,val conversationId:String?=null) {
    override fun toString()="LilaTaskSummary(revision=$revision,state=$state)"
}
data class LilaTaskDirectoryPage(val tasks:List<LilaTaskSummary>,val nextCursor:String?)
data class LilaTaskStep(val id:String,val expectedResult:String,val verification:String)
data class LilaTaskCheckpoint(val stepId:String,val kind:String,val exitCode:Int?,val sha256:String?,val gitCommit:String?)
data class LilaTaskDetail(val summary:LilaTaskSummary,val deliverables:List<String>,val acceptance:List<String>,
    val steps:List<LilaTaskStep>,val checkpoints:List<LilaTaskCheckpoint>,val workspaceId:String?=null) {
    override fun toString()="LilaTaskDetail(state=${summary.state},revision=${summary.revision})"
}
data class LilaTaskEvent(val revision:Long,val recordedAt:Long,val state:String,
                         val activeStep:String?,val checkpointCount:Int,val errorCode:String?)
data class LilaTaskEventPage(val events:List<LilaTaskEvent>,val nextAfter:Long?)
data class LilaExperienceCheck(val criterionIndex:Int,val check:String,val assessment:String)
data class LilaTaskReflection(val status:String,val findings:List<String>,val mismatchCriteria:List<Int>)
data class LilaTaskReview(val sourceRevision:Long,val assessment:String,val checks:List<LilaExperienceCheck>,
                          val reflection:LilaTaskReflection?)
internal data class LilaReviewedTaskPlan(val task:LilaTaskSummary,val planId:String,val planRevision:Long,
    val digest:String,val workspace:String,val projectImage:String?,val goalJson:String,val planJson:String,
    val steps:List<String>,val touchesWorkspace:Boolean) {
    override fun toString()="LilaReviewedTaskPlan(taskRevision=${task.revision},planRevision=$planRevision)"
}
data class LilaPlanOnlyDraft(val objective:String,val deliverable:String,val acceptance:String,
                            val conversationId:String,val requestKey:String) {
    override fun toString()="LilaPlanOnlyDraft(A0)"
}
internal data class LilaTaskExecutionOptions(val workspaces:List<String>,val checks:List<String>,val autonomy:String="A1")
internal data class LilaExecutableCriterion(val acceptance:String,val path:String,val check:String,
    val expectedSha256:String?,val expectedGitCommit:String?)
internal data class LilaExecutableDraft(val objective:String,val deliverable:String,val acceptance:String,
    val conversationId:String,val workspaceId:String,val path:String,val check:String,
    val expectedSha256:String?,val expectedGitCommit:String?,val requestKey:String,val autonomy:String="A1",
    val rememberVerifiedOutcome:Boolean=false,val additionalCriteria:List<LilaExecutableCriterion> = emptyList()){
    val criteria get()=listOf(LilaExecutableCriterion(acceptance,path,check,expectedSha256,expectedGitCommit))+additionalCriteria
    override fun toString()="LilaExecutableDraft($autonomy)"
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
            state,str(j,"objective",2048),autonomy,checkpoints,plans,optional(j,"active_step",80),optional(j,"error_code",40),optional(j,"conversation_id",128))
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
    suspend fun events(taskId:String,after:Long=0):LilaTaskEventPage {
        if(after<0)invalid()
        val path="/v1/lila/tasks/"+id(taskId)+"/event-directory?after=$after&limit=25"
        val json=api.requestJson("GET",path,maxResponseBytes=256*1024)
        if(json.opt("task_id")!=taskId||!json.has("next_after"))invalid()
        val rows=json.optJSONArray("events") ?: invalid()
        if(rows.length()>25)invalid()
        var last=after
        val entries=(0 until rows.length()).map{
            val row=rows.optJSONObject(it) ?: invalid()
            val revision=long(row,"revision",1)
            val state=str(row,"state",40)
            if(revision<=last||state !in states)invalid()
            last=revision
            LilaTaskEvent(revision,long(row,"recorded_at_ms",0),state,optional(row,"active_step",96),
                count(row,"checkpoint_count"),optional(row,"error_code",40))
        }
        val next=if(json.isNull("next_after"))null else long(json,"next_after",1)
        if(next!=null&&(next<=after||next!=entries.lastOrNull()?.revision))invalid()
        return LilaTaskEventPage(entries,next)
    }
    fun canReadReview(task:LilaTaskSummary)=task.state in setOf("completed","failed","cancelled","interrupted","outcome_unknown")
    suspend fun review(task:LilaTaskSummary):LilaTaskReview {
        if(!canReadReview(task)||task.revision<1)invalid()
        val path="/v1/lila/experiences/tasks/"+id(task.id)+"/"+task.revision
        val json=api.requestJson("GET",path,maxResponseBytes=128*1024)
        val exp=json.optJSONObject("experience") ?: invalid()
        if(exp.opt("source_id")!=task.id || long(exp,"source_revision",1)!=task.revision ||
            long(exp,"identity_revision",1)!=task.identityRevision || exp.opt("state")!=task.state ||
            long(exp,"protocol_version",1)!=1L)invalid()
        val experience=id(str(exp,"experience_id",36));long(exp,"recorded_at_ms",0)
        val assessment=str(exp,"assessment",20)
        if(assessment !in setOf("verified","discrepancy","inconclusive") ||
            (assessment=="verified"&&task.state!="completed"))invalid()
        val rows=exp.optJSONArray("checks") ?: invalid()
        if(rows.length()>8)invalid()
        val checks=(0 until rows.length()).map{
            val row=rows.optJSONObject(it) ?: invalid()
            val index=long(row,"criterion_index",0)
            val assessed=str(row,"assessment",20)
            if(index>7||assessed !in setOf("satisfied","mismatch","not_observed"))invalid()
            LilaExperienceCheck(index.toInt(),str(row,"check",80),assessed)
        }
        if(checks.map{it.criterionIndex}.distinct().size!=checks.size ||
            (assessment=="verified"&&checks.any{it.assessment!="satisfied"}) ||
            (assessment=="discrepancy"&&checks.none{it.assessment=="mismatch"}))invalid()
        val reflect=json.optJSONObject("reflection")
        if(reflect==null&&!json.isNull("reflection"))invalid()
        if(!json.has("reflection"))invalid()
        val reflection=reflect?.let{r->
            if(r.opt("experience_id")!=experience||long(r,"protocol_version",1)!=1L)invalid()
            long(r,"recorded_at_ms",0)
            val status=str(r,"status",12)
            if(status !in setOf("completed","cancelled"))invalid()
            val findingsArray=r.optJSONArray("findings") ?: invalid()
            val mismatchArray=r.optJSONArray("mismatch_criteria") ?: invalid()
            if(findingsArray.length()>4||mismatchArray.length()>8)invalid()
            val findings=(0 until findingsArray.length()).map{idx->
                (findingsArray.opt(idx) as? String ?: invalid()).also{if(it !in setOf("verified_outcome","criterion_mismatch","missing_verification","cause_unconfirmed"))invalid()}
            }
            val mismatch=(0 until mismatchArray.length()).map{idx->
                (mismatchArray.opt(idx) as? Int ?: invalid()).also{if(it !in 0..7)invalid()}
            }
            val expected=if(status=="cancelled")emptyList() else if(assessment=="verified")listOf("verified_outcome")
                else if(checks.any{it.assessment=="mismatch"})listOf("criterion_mismatch","cause_unconfirmed")
                else listOf("missing_verification","cause_unconfirmed")
            val expectedMismatch=if(status=="cancelled")emptyList() else checks.filter{it.assessment=="mismatch"}.map{it.criterionIndex}
            if(findings!=expected||mismatch!=expectedMismatch)invalid()
            LilaTaskReflection(status,findings,mismatch)
        }
        return LilaTaskReview(task.revision,assessment,checks,reflection)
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
    suspend fun detail(taskId:String):LilaTaskDetail =
        parseDetail(api.requestJson("GET","/v1/lila/tasks/"+id(taskId),maxResponseBytes=2*1024*1024),taskId)
    fun canMonitor(task:LilaTaskSummary)=task.state in setOf("created","planning","queued","running","verifying")
    internal suspend fun refreshDetail(previous:LilaTaskDetail):LilaTaskDetail{
        val current=detail(previous.summary.id)
        if(current.summary.revision<previous.summary.revision||
            current.summary.identityRevision!=previous.summary.identityRevision||
            current.summary.conversationId!=previous.summary.conversationId||
            current.summary.objective!=previous.summary.objective||current.summary.autonomy!=previous.summary.autonomy||
            current.deliverables!=previous.deliverables||current.acceptance!=previous.acceptance||
            (current.summary.revision==previous.summary.revision&&current!=previous))invalid()
        return current
    }
    fun canReviewExecutablePlan(task:LilaTaskSummary)=task.state=="awaiting_approval"&&task.autonomy in setOf("A1","A2")
    fun canRevokePlan(task:LilaTaskSummary)=task.state in setOf("queued","running","paused")&&task.autonomy in setOf("A1","A2")
    fun canPause(task:LilaTaskSummary)=task.state in setOf("queued","running")
    fun canResume(task:LilaTaskSummary)=task.state=="paused"
    internal suspend fun reviewExecutablePlan(taskId:String):LilaReviewedTaskPlan {
        val raw=api.requestJson("GET","/v1/lila/tasks/"+id(taskId),maxResponseBytes=2*1024*1024)
        val detail=parseDetail(raw,taskId)
        if(!canReviewExecutablePlan(detail.summary)&&!canRevokePlan(detail.summary))invalid()
        val goal=raw.optJSONObject("goal") ?: invalid()
        val plan=raw.optJSONObject("plan") ?: invalid()
        if(goal.keys().asSequence().toSet()!=setOf("protocol_version","objective","deliverables","acceptance","constraints","dependencies","evidence","workspace_id","conversation_id","autonomy","remember_verified_outcome","priority","budget"))invalid()
        if(plan.keys().asSequence().toSet()!=setOf("protocol_version","steps","plan_id","revision","digest","planning_lesson","recovery_generation"))invalid()
        if(long(goal,"protocol_version",1)!=1L||long(plan,"protocol_version",1)!=1L)invalid()
        val workspace=str(goal,"workspace_id",96)
        if(!Regex("[a-zA-Z0-9._-]{1,96}").matches(workspace))invalid()
        val planId=id(str(plan,"plan_id",36));val revision=long(plan,"revision",1)
        if(revision>3)invalid()
        val digest=str(plan,"digest",64);if(!Regex("[a-f0-9]{64}").matches(digest))invalid()
        val image=optional(raw,"project_image_id",71)
        if(image!=null&&!Regex("sha256:[a-f0-9]{64}").matches(image))invalid()
        val evidence=goal.optJSONArray("evidence") ?: invalid()
        if(evidence.length()!=detail.acceptance.size||evidence.length() !in 1..8)invalid()
        val rows=plan.optJSONArray("steps") ?: invalid()
        if(rows.length() !in 1..16)invalid()
        val steps=mutableListOf<String>();var writes=false
        val knownTools=setOf("workspace.inspect","workspace.metadata","workspace.read","python.syntax_test","workspace.create_empty",
            "git.info","git.status","git.diff","python.project_build","python.project_test")
        for(idx in 0 until rows.length()){
            val row=rows.optJSONObject(idx) ?: invalid()
            if(row.keys().asSequence().toSet()!=setOf("id","tool_id","tool_version","arguments","dependencies","expected_result","verification","timeout_seconds","retry_limit"))invalid()
            val tool=str(row,"tool_id",96)
            if(tool !in knownTools)invalid()
            if(tool=="workspace.create_empty")writes=true
            if(tool.startsWith("python.project_")&&image==null)invalid()
            val args=row.optJSONObject("arguments") ?: invalid()
            if(args.keys().asSequence().toSet()!=setOf("path"))invalid()
            val path=str(args,"path",240);if(path.any{it.isISOControl()})invalid()
            val timeout=long(row,"timeout_seconds",1);val retry=long(row,"retry_limit",0)
            val toolVersion=long(row,"tool_version",1)
            if(timeout>30||retry>2||toolVersion>100)invalid()
            val dependencies=row.optJSONArray("dependencies") ?: invalid()
            if(dependencies.length()>16)invalid()
            steps.add("${str(row,"id",96)} · $tool v$toolVersion · $path · ${str(row,"verification",96)} · до $timeout с · повторы $retry")
        }
        // Render the complete authenticated server contract, not a reconstruction that could omit fields.
        return LilaReviewedTaskPlan(detail.summary,planId,revision,digest,workspace,image,goal.toString(2),plan.toString(2),steps,writes)
    }
    internal suspend fun approveReviewedPlan(review:LilaReviewedTaskPlan,confirmed:Boolean):LilaTaskDetail {
        if(!confirmed||!canReviewExecutablePlan(review.task)||!Regex("[a-f0-9]{64}").matches(review.digest))invalid()
        val response=api.requestJson("POST","/v1/lila/tasks/"+id(review.task.id)+"/approvals",
            JSONObject().put("revision",review.task.revision).put("digest",review.digest)
                .put("decision","approve").put("ttl_seconds",120),maxResponseBytes=2*1024*1024)
        val detail=parseDetail(response,review.task.id)
        if(detail.summary.revision!=review.task.revision+1||detail.summary.state!="queued"||
            detail.summary.identityRevision!=review.task.identityRevision||
            response.optJSONObject("goal")?.toString(2)!=review.goalJson||
            response.optJSONObject("plan")?.toString(2)!=review.planJson||
            optional(response,"project_image_id",71)!=review.projectImage)invalid()
        return detail
    }
    internal suspend fun reviewPlanDecision(review:LilaReviewedTaskPlan,decision:String,confirmed:Boolean):LilaTaskDetail {
        if(!confirmed||!Regex("[a-f0-9]{64}").matches(review.digest)||
            !(decision=="reject"&&canReviewExecutablePlan(review.task)||decision=="revoke"&&canRevokePlan(review.task)))invalid()
        val response=api.requestJson("POST","/v1/lila/tasks/"+id(review.task.id)+"/approvals",
            JSONObject().put("revision",review.task.revision).put("digest",review.digest)
                .put("decision",decision).put("ttl_seconds",120),maxResponseBytes=2*1024*1024)
        val detail=parseDetail(response,review.task.id)
        val expected=if(decision=="reject")setOf("cancelled") else setOf("awaiting_approval","outcome_unknown")
        if(detail.summary.revision!=review.task.revision+1||detail.summary.state !in expected||
            detail.summary.identityRevision!=review.task.identityRevision||
            response.optJSONObject("goal")?.toString(2)!=review.goalJson||
            response.optJSONObject("plan")?.toString(2)!=review.planJson||
            optional(response,"project_image_id",71)!=review.projectImage)invalid()
        return detail
    }
    internal suspend fun control(original:LilaTaskDetail,action:String,confirmed:Boolean):LilaTaskDetail {
        val task=original.summary
        if(!confirmed||!(action=="pause"&&canPause(task)||action=="resume"&&canResume(task)))invalid()
        val updated=parseDetail(api.requestJson("POST","/v1/lila/tasks/"+id(task.id)+"/"+action,
            JSONObject().put("revision",task.revision),maxResponseBytes=2*1024*1024),task.id)
        val expected=if(action=="pause")setOf("paused","outcome_unknown")else setOf("queued","awaiting_approval")
        if(updated.summary.revision!=task.revision+1||updated.summary.state !in expected||
            updated.summary.identityRevision!=task.identityRevision||updated.summary.objective!=task.objective||
            updated.summary.autonomy!=task.autonomy||updated.summary.conversationId!=task.conversationId||updated.deliverables!=original.deliverables||
            updated.acceptance!=original.acceptance||updated.steps!=original.steps)invalid()
        return updated
    }
    fun canReplan(task:LilaTaskSummary)=task.state in setOf("planned","awaiting_approval","failed")
    internal suspend fun replan(original:LilaTaskDetail,confirmed:Boolean):LilaTaskDetail{
        val task=original.summary
        if(!confirmed||!canReplan(task))invalid()
        val updated=parseDetail(api.requestJson("POST","/v1/lila/tasks/"+id(task.id)+"/replan",
            JSONObject().put("revision",task.revision),maxResponseBytes=2*1024*1024),task.id)
        if(updated.summary.revision!=task.revision+1||updated.summary.state!="planning"||
            updated.summary.checkpointCount!=0||updated.summary.identityRevision!=task.identityRevision||
            updated.summary.objective!=task.objective||updated.summary.autonomy!=task.autonomy||
            updated.summary.conversationId!=task.conversationId||updated.acceptance!=original.acceptance||
            updated.deliverables!=original.deliverables)invalid()
        return updated
    }
    fun canCancel(task:LilaTaskSummary)=task.state in setOf("created","planning","planned","awaiting_approval","queued","running","paused","verifying","interrupted")
    suspend fun cancel(task:LilaTaskSummary,confirmed:Boolean):LilaTaskDetail {
        if(!confirmed||!canCancel(task))invalid()
        val result=parseDetail(api.requestJson("POST","/v1/lila/tasks/"+id(task.id)+"/cancel",
            JSONObject().put("revision",task.revision),maxResponseBytes=2*1024*1024),task.id)
        if(result.summary.revision!=task.revision+1 || result.summary.identityRevision!=task.identityRevision
            || result.summary.state !in setOf("cancelled","outcome_unknown") || result.summary.objective!=task.objective)invalid()
        return result
    }
    suspend fun createPlanOnly(draft:LilaPlanOnlyDraft,confirmed:Boolean):LilaTaskDetail {
        if(!confirmed)invalid()
        fun valid(value:String,max:Int)=value==value.trim()&&value.length in 1..max&&value.none{it=='\u0000'}
        if(!valid(draft.objective,2048)||!valid(draft.deliverable,512)||!valid(draft.acceptance,512))invalid()
        id(draft.conversationId);id(draft.requestKey)
        val payload=JSONObject().put("objective",draft.objective)
            .put("deliverables",JSONArray().put(draft.deliverable))
            .put("acceptance",JSONArray().put(draft.acceptance))
            .put("conversation_id",draft.conversationId).put("autonomy","A0")
            .put("workspace_id",JSONObject.NULL).put("evidence",JSONArray())
            .put("remember_verified_outcome",false)
        val response=api.requestJson("POST","/v1/lila/tasks",payload,idempotencyKey=draft.requestKey,maxResponseBytes=2*1024*1024)
        val taskId=id(str(response,"task_id",36))
        val goal=response.optJSONObject("goal") ?: invalid()
        val result=parseDetail(response,taskId)
        if(result.summary.autonomy!="A0"||result.summary.objective!=draft.objective
            ||result.deliverables!=listOf(draft.deliverable)||result.acceptance!=listOf(draft.acceptance)
            ||goal.opt("conversation_id")!=draft.conversationId||!goal.isNull("workspace_id")
            ||goal.optJSONArray("evidence")?.length()!=0||goal.opt("remember_verified_outcome")!=false)invalid()
        return result
    }
    private val a1Checks=setOf("directory","regular_file","sha256","git_head","git_status","git_diff")
    private val knownChecks=a1Checks+setOf("exit_zero","created_empty_file","project_build","project_tests")
    internal suspend fun executionOptions(autonomy:String="A1"):LilaTaskExecutionOptions{
        if(autonomy !in setOf("A1","A2"))invalid()
        val path="/v1/lila/tasks/execution-options"+if(autonomy=="A2")"?autonomy=A2" else ""
        val json=api.requestJson("GET",path,maxResponseBytes=16*1024)
        if(json.keys().asSequence().toSet()!=setOf("workspaces","checks"))invalid()
        fun options(key:String,max:Int,valid:(String)->Boolean):List<String>{
            val values=json.optJSONArray(key) ?: invalid()
            if(values.length()>max)invalid()
            val list=(0 until values.length()).map{(values.opt(it) as? String ?: invalid()).also{v->if(!valid(v))invalid()}}
            if(list.distinct().size!=list.size)invalid()
            return list
        }
        return LilaTaskExecutionOptions(options("workspaces",8){Regex("[a-zA-Z0-9._-]{1,96}").matches(it)},
            options("checks",32){it in knownChecks}.filter{autonomy=="A2"||it in a1Checks},autonomy)
    }
    private fun validRelativePath(path:String):Boolean{
        if(path==".")return true
        if(path.length !in 1..240)return false
        val parts=path.split("/")
        if(parts.size>12)return false
        val names=setOf("con","aux","prn","nul","id_rsa","id_ed25519","credentials","secrets","kubeconfig")+
            (0..9).flatMap{listOf("com$it","lpt$it")}
        val suffixes=setOf("env","pem","pfx","p12","key","sqlite","sqlite3","db")
        return parts.all{part->
            val lower=part.lowercase(java.util.Locale.ROOT)
            Regex("[a-zA-Z0-9_][a-zA-Z0-9_. -]{0,127}").matches(part)&&!part.endsWith(".")&&!part.endsWith(" ")&&
                lower.substringBefore(".").trimEnd(' ','.') !in names&&lower.substringAfter(".","").substringAfterLast(".") !in suffixes
        }
    }
    internal fun validExecutableDraft(draft:LilaExecutableDraft,options:LilaTaskExecutionOptions):Boolean{
        fun valid(value:String,max:Int)=value==value.trim()&&value.length in 1..max&&value.none{it=='\u0000'}
        val criteria=draft.criteria
        if(draft.autonomy!=options.autonomy||draft.autonomy !in setOf("A1","A2")||
            !valid(draft.objective,2048)||!valid(draft.deliverable,512)||
            draft.workspaceId !in options.workspaces||!Regex("[a-zA-Z0-9._-]{1,96}").matches(draft.workspaceId)||
            criteria.size !in 1..8||criteria.map{it.path to it.check}.distinct().size!=criteria.size)return false
        if(criteria.filter{it.check in setOf("project_build","project_tests")}.mapNotNull{it.expectedGitCommit}.distinct().size>1)return false
        for(item in criteria){
            val project=item.check in setOf("project_build","project_tests")
            if(!valid(item.acceptance,512)||item.check !in options.checks||item.check !in knownChecks||
                (draft.autonomy=="A1"&&item.check !in a1Checks)||!validRelativePath(item.path)||
                (item.expectedSha256!=null&&(item.check!="sha256"||!Regex("[a-f0-9]{64}").matches(item.expectedSha256)))||
                (item.expectedGitCommit!=null&&(!(project||item.check=="git_head")||!Regex("[a-f0-9]{40}").matches(item.expectedGitCommit)))||
                (project&&(item.path!="."||item.expectedGitCommit==null))||
                (item.check=="exit_zero"&&!item.path.endsWith(".py"))||
                (item.check in setOf("created_empty_file","git_diff","regular_file","sha256")&&item.path=="."))return false
        }
        return runCatching{id(draft.conversationId);id(draft.requestKey);true}.getOrDefault(false)
    }
    internal suspend fun createExecutable(draft:LilaExecutableDraft,options:LilaTaskExecutionOptions,confirmed:Boolean):LilaTaskDetail{
        if(!confirmed||!validExecutableDraft(draft,options))invalid()
        val criteria=draft.criteria
        val evidence=JSONArray()
        criteria.forEach{item->evidence.put(JSONObject().put("path",item.path).put("check",item.check)
            .put("expected_sha256",item.expectedSha256 ?: JSONObject.NULL)
            .put("expected_git_commit",item.expectedGitCommit ?: JSONObject.NULL))}
        val payload=JSONObject().put("objective",draft.objective)
            .put("deliverables",JSONArray().put(draft.deliverable)).put("acceptance",JSONArray(criteria.map{it.acceptance}))
            .put("conversation_id",draft.conversationId).put("autonomy",draft.autonomy)
            .put("workspace_id",draft.workspaceId).put("evidence",evidence)
            .put("remember_verified_outcome",draft.rememberVerifiedOutcome)
        val response=api.requestJson("POST","/v1/lila/tasks",payload,idempotencyKey=draft.requestKey,maxResponseBytes=2*1024*1024)
        val result=parseDetail(response,id(str(response,"task_id",36)))
        val goal=response.optJSONObject("goal") ?: invalid()
        val confirmedEvidence=goal.optJSONArray("evidence") ?: invalid()
        if(result.summary.autonomy!=draft.autonomy||result.summary.objective!=draft.objective||
            result.deliverables!=listOf(draft.deliverable)||result.acceptance!=criteria.map{it.acceptance}||
            goal.opt("conversation_id")!=draft.conversationId||goal.opt("workspace_id")!=draft.workspaceId||
            confirmedEvidence.length()!=criteria.size||goal.opt("remember_verified_outcome")!=draft.rememberVerifiedOutcome)invalid()
        criteria.forEachIndexed{idx,criterion->
            val item=confirmedEvidence.optJSONObject(idx) ?: invalid()
            if(item.opt("path")!=criterion.path||item.opt("check")!=criterion.check||
                optional(item,"expected_sha256",64)!=criterion.expectedSha256||optional(item,"expected_git_commit",40)!=criterion.expectedGitCommit)invalid()
        }
        return result
    }
    private fun parseDetail(j:JSONObject,taskId:String):LilaTaskDetail {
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
            .put("conversation_id",goal.opt("conversation_id"))
            .put("active_step",j.opt("active_step")).put("error_code",j.opt("error_code"))
        return LilaTaskDetail(parse(mapped),strings(goal,"deliverables"),strings(goal,"acceptance"),steps,checkpoints,
            optional(goal,"workspace_id",96)?.takeIf{Regex("[a-zA-Z0-9._-]{1,96}").matches(it)})
    }
}
