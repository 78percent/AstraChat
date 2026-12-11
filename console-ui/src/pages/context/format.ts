import dayjs from "dayjs";

export const date = (value: number) =>
  dayjs(value * 1000).format("MM-DD HH:mm:ss");
