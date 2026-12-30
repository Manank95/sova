import { useQuery } from "@tanstack/react-query";
import { strategiesQuery } from "../../api/queries";
import { humanize } from "../../lib/format";
import { useMe } from "../../shell/MeContext";
import { strategyTitle } from "../strategies/strategyName";

export const capital = (words: string): string => words.charAt(0).toUpperCase() + words.slice(1);

/** "core_index" as words with a capital: "Core index". */
export const readable = (key: string): string => capital(humanize(key).trim());

/** Strategy keys to readable names, for the screens whose rows carry only the key. Someone
 * without the performance section cannot read the strategy list: they get the key as words. */
export function useStrategyName(): (key: string) => string {
  const me = useMe();
  const { data } = useQuery({ ...strategiesQuery, enabled: me.sections.includes("positions") && me.sections.includes("performance") });
  return (key) => {
    const name = data?.find((row) => row.key === key)?.name;
    return name ? strategyTitle(name, key) : readable(key);
  };
}
