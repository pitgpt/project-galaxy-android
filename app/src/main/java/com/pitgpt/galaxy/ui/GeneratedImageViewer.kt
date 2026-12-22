package com.pitgpt.galaxy.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties

internal data class ImageViewport(val zoom:Float=1f,val x:Float=0f,val y:Float=0f)

internal fun nextImageViewport(current:ImageViewport,zoomFactor:Float,dx:Float,dy:Float,
    width:Float,height:Float,fittedWidth:Float,fittedHeight:Float):ImageViewport {
    if(!listOf(zoomFactor,dx,dy,width,height,fittedWidth,fittedHeight).all{it.isFinite()} ||
        zoomFactor<=0f || width<=0f || height<=0f || fittedWidth<=0f || fittedHeight<=0f) return current
    val zoom=(current.zoom*zoomFactor).coerceIn(1f,5f)
    val limitX=((fittedWidth*zoom-width)/2f).coerceAtLeast(0f)
    val limitY=((fittedHeight*zoom-height)/2f).coerceAtLeast(0f)
    return ImageViewport(zoom,if(limitX==0f)0f else (current.x+dx).coerceIn(-limitX,limitX),
        if(limitY==0f)0f else (current.y+dy).coerceIn(-limitY,limitY))
}

/** Reuses the already bounded, in-memory preview. Never downloads or regenerates an image. */
@Composable
internal fun GeneratedImageViewer(bitmap:ImageBitmap,onClose:()->Unit) {
    var viewport by remember(bitmap){mutableStateOf(ImageViewport())}
    Dialog(onDismissRequest=onClose,properties=DialogProperties(usePlatformDefaultWidth=false)) {
        Column(Modifier.fillMaxSize().background(Color.Black).padding(8.dp)) {
            Row(Modifier.fillMaxWidth(),verticalAlignment=Alignment.CenterVertically) {
                TextButton(onClick=onClose){Text("‹ ЗАКРЫТЬ",color=Color.White)}
                Spacer(Modifier.weight(1f))
                TextButton(onClick={viewport=ImageViewport()}){Text("СБРОСИТЬ",color=Color.White)}
            }
            BoxWithConstraints(Modifier.fillMaxWidth().weight(1f).clipToBounds(),contentAlignment=Alignment.Center) {
                val density=LocalDensity.current
                val width=with(density){maxWidth.toPx()}
                val height=with(density){maxHeight.toPx()}
                val fit=minOf(width/bitmap.width,height/bitmap.height)
                val fittedWidth=bitmap.width*fit
                val fittedHeight=bitmap.height*fit
                val transforms=rememberTransformableState { zoom,pan,_ ->
                    viewport=nextImageViewport(viewport,zoom,pan.x,pan.y,width,height,fittedWidth,fittedHeight)
                }
                LaunchedEffect(width,height){viewport=ImageViewport()}
                Box(Modifier.fillMaxSize().transformable(transforms),contentAlignment=Alignment.Center) {
                    Image(bitmap,"Сохранённое изображение",
                        modifier=Modifier.fillMaxSize().graphicsLayer {
                            scaleX=viewport.zoom;scaleY=viewport.zoom
                            translationX=viewport.x;translationY=viewport.y
                        },contentScale=ContentScale.Fit)
                }
            }
            Text("Разведи пальцы для увеличения, перетащи изображение.",color=Color.White,modifier=Modifier.padding(12.dp))
        }
    }
}
