SECTIONS {
  .phase_leaf ALIGN(1024) : { *(.phase_leaf) }
}
INSERT BEFORE .text;
