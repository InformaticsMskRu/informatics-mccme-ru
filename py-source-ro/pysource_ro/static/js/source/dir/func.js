function reload_page(block_num, source_id, subject_id)
{
    var cnt = parseInt(jQuery("#select_page_cnt_" + block_num).val(), 10) || 5;
    document.location.href = '/py-source/source/dir/' + source_id + '-' + subject_id + '?cnt=' + cnt;
}
