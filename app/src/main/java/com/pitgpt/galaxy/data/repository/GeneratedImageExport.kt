package com.pitgpt.galaxy.data.repository

import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.core.repository.GeneratedImageRepository
import java.io.OutputStream
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/** User-selected copy only: owner and integrity checked before opening any output. */
internal suspend fun exportGeneratedImageCopy(
    repository:GeneratedImageRepository,
    expected:StoredGeneratedImage,
    isCurrentOwner:()->Boolean,
    openOutput:()->OutputStream?
) {
    check(isCurrentOwner()){"Сеанс владельца изменился."}
    check(repository.get(expected.assetId)==expected){"Изображение отсутствует или изменилось."}
    check(isCurrentOwner()){"Сеанс владельца изменился."}
    val bytes=repository.read(expected.assetId)
    try{
        withContext(Dispatchers.IO){
            check(isCurrentOwner()){"Сеанс владельца изменился."}
            val digest=MessageDigest.getInstance("SHA-256").digest(bytes).joinToString(""){"%02x".format(it)}
            check(bytes.size.toLong()==expected.byteSize&&digest.equals(expected.sha256,ignoreCase=true)){
                "Целостность изображения не подтверждена."
            }
            currentCoroutineContext().ensureActive()
            check(isCurrentOwner()){"Сеанс владельца изменился."}
            val output=openOutput() ?: error("Выбранное место недоступно.")
            output.use{stream->
                var offset=0
                while(offset<bytes.size){
                    currentCoroutineContext().ensureActive()
                    check(isCurrentOwner()){"Сеанс владельца изменился."}
                    val count=minOf(64*1024,bytes.size-offset)
                    stream.write(bytes,offset,count)
                    offset+=count
                }
                check(isCurrentOwner()){"Сеанс владельца изменился."}
                stream.flush()
            }
        }
    }finally{bytes.fill(0)}
}

internal fun imageExportName(image:StoredGeneratedImage):String {
    val extension=when(image.mimeType){"image/png"->"png";"image/jpeg"->"jpg";"image/webp"->"webp";else->error("Unsupported image")}
    val safe=image.assetId.filter{it in '0'..'9'||it in 'a'..'f'||it in 'A'..'F'||it=='-'}.take(12)
    return "Galaxy-${safe.ifBlank{"image"}}.$extension"
}
