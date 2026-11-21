#!/usr/bin/env Rscript
# Independent GGIR pipeline. Uses same *requested settings* but not a claim of
# identical preprocessing/scoring with ActiLab/pyActigraphy.
args <- commandArgs(trailingOnly=TRUE)
if (length(args) != 9L) stop('Usage: Rscript ggir_harmonized.R FILE OUT TIMEZONE EPOCH NONWEAR MIN_HOURS CALIBRATE THRESHOLD_LIG MAX_PART')
if (!requireNamespace('GGIR',quietly=TRUE)) stop('Install GGIR: install.packages("GGIR",type="binary")')
recording <- normalizePath(args[1], mustWork=TRUE)
output <- normalizePath(args[2], mustWork=FALSE)
dir.create(output,recursive=TRUE,showWarnings=FALSE)
tz <- args[3]
epoch <- as.integer(args[4]); stopifnot(epoch %in% c(5L,10L,15L,30L,60L))
nonwear <- args[5];stopifnot(nonwear %in% c('2013','2023'))
min_hours <- as.numeric(args[6]);stopifnot(is.finite(min_hours),min_hours>0,min_hours<=24)
calibrate <- tolower(args[7])=='true'
threshold <- as.numeric(args[8]);stopifnot(is.finite(threshold),threshold>0)
maxpart <- as.integer(args[9]);stopifnot(maxpart %in% c(2L,5L,6L))
steps <- list()
for (part in seq_len(maxpart)) {
  start <- proc.time()[['elapsed']]
  error <- NULL
  cat(sprintf('GGIR part %d of %d\n',part,maxpart))
  tryCatch({
    GGIR::GGIR(mode=part,datadir=recording,outputdir=output,
      studyname='ActiLab_Batch_Validation', overwrite=FALSE,do.parallel=FALSE,
      windowsizes=c(epoch,900,3600), nonwear_approach=nonwear,
      do.cal=calibrate, do.enmo=TRUE, desiredtz=tz, includedaycrit=min_hours,
      threshold.lig=threshold,acc.metric='ENMO', do.imp=FALSE,
      part2CR=TRUE,part6CR=(maxpart==6L),part6DFA=FALSE,
      epochvalues2csv=TRUE,
      do.report=if(part %in% c(2L,4L,5L,6L)) part else c(),
      print.filename=TRUE)
  },error=function(e){error<<-conditionMessage(e)})
  steps[[length(steps)+1]] <- data.frame(part=part,success=is.null(error),
    seconds=proc.time()[['elapsed']]-start,error=if(is.null(error))'' else error)
  write.csv(do.call(rbind,steps),file.path(output,'ggir_part_timing.csv'),row.names=FALSE)
  if (!is.null(error)) stop(sprintf('GGIR part %d failed: %s',part,error))
}
writeLines(c(
 paste0('GGIR_version=',as.character(utils::packageVersion('GGIR'))),
 paste0('R_version=',R.version.string),
 paste0('timezone=',tz),paste0('epoch_seconds=',epoch),
 paste0('nonwear_approach=',nonwear),paste0('includedaycrit=',min_hours),
 paste0('do.cal=',calibrate),paste0('threshold.lig=',threshold),
 'do.imp=FALSE','do.enmo=TRUE','part2CR=TRUE',
 paste0('part6CR=',maxpart==6L),
 'IS/IV in GGIR >=3.1-6 use native thresholded and missingness-aware computation',
 'Sleep scoring and nonwear differ from ActiLab; see parameter_equivalence_audit.csv'
 ),file.path(output,'ggir_config_audit.txt'))
